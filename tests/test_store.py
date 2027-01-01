"""Queue, ledger and schema behaviour on a real PostgreSQL."""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg
import pytest
from prometheus_client import REGISTRY
from psycopg.rows import dict_row

import antibody.api.metrics  # noqa: F401  registers the request metrics
from antibody.domain.access import Principal
from antibody.services import jobs, ledger, telemetry
from antibody.services.errors import Conflict
from antibody.store import credentials
from antibody.store.db import Database, migrate, one

pytestmark = pytest.mark.db


def in_threads(count: int, action: Callable[[int], Any]) -> list[Any]:
    results: list[Any] = [None] * count
    barrier = threading.Barrier(count)

    def body(index: int) -> None:
        barrier.wait()
        try:
            results[index] = action(index)
        except Exception as error:
            results[index] = error

    threads = [threading.Thread(target=body, args=(i,)) for i in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


def test_migration_is_idempotent_and_detects_edits(database_url: str) -> None:
    with psycopg.connect(database_url, row_factory=dict_row) as connection:
        assert migrate(connection) == []
        with connection.transaction(force_rollback=True):
            connection.execute("UPDATE schema_migrations SET sha256 = 'x'")
            with pytest.raises(RuntimeError, match="changed after"):
                migrate(connection)


def test_application_role_cannot_read_labels_or_write_gate_evidence(
    db: Database, database_url: str
) -> None:
    for statement in (
        "SELECT * FROM evaluator.labels",
        "INSERT INTO case_results VALUES ('t','e','c','s','x',true,true)",
        "UPDATE evaluations SET decision = '{}'",
        "DELETE FROM audit",
        "CREATE TABLE extra (x int)",
    ):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.tx() as tx:
            tx.execute(statement)  # type: ignore[call-overload]
    evaluator = Database(database_url, "antibody_evaluator", size=1)
    with evaluator.tx() as tx:
        tx.execute("SELECT count(*) FROM evaluator.labels")
    evaluator.close()


def test_the_worker_cannot_read_accounts_or_change_what_a_job_asks(
    db: Database, database_url: str, tenant: str
) -> None:
    with db.tx() as tx:
        job = jobs.enqueue(tx, tenant, f"k-{tenant}", {"size": 1})
    worker = Database(database_url, "antibody_worker", size=1)
    evaluator = Database(database_url, "antibody_evaluator", size=1)
    for table in ("principals", "sessions", "memberships", "login_failures", "commands"):
        for pool in (worker, evaluator):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), pool.tx() as tx:
                tx.execute(f"SELECT 1 FROM {table}")  # type: ignore[arg-type]
    for pool in (db, worker):
        for change in ("payload = '{}'", "kind = 'x'", "tenant_id = 'x'"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege), pool.tx() as tx:
                tx.execute(f"UPDATE jobs SET {change} WHERE job_id = %s", (job,))  # type: ignore[arg-type]
    with worker.tx() as tx:
        assert jobs.lease(tx, "w", 30, [f"k-{tenant}"]) is not None
    worker.close()
    evaluator.close()


def test_logins_act_only_as_their_roles_and_end(database_url: str) -> None:
    with psycopg.connect(database_url, row_factory=dict_row, autocommit=True) as owner:
        url = credentials.issue(owner, database_url, "worker", 1)
        with psycopg.connect(url) as login:
            for forbidden in ("SELECT 1 FROM jobs", "SET ROLE antibody_app", "SET ROLE antibody",
                              "CREATE ROLE other"):  # fmt: skip
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    login.execute(forbidden)  # type: ignore[call-overload]
                login.rollback()
            login.execute("SET ROLE antibody_worker")
            login.execute("SELECT 1 FROM jobs")
            login.commit()
            renewed = credentials.issue(owner, database_url, "worker", -1)
            with pytest.raises(psycopg.OperationalError, match="password authentication failed"):
                psycopg.connect(renewed)
            login.execute("SELECT 1")
            login.commit()
            assert len(credentials.revoke(owner, "worker")) == 2
            with pytest.raises(psycopg.OperationalError):
                login.execute("SELECT 1")
        with pytest.raises(psycopg.OperationalError):
            psycopg.connect(url)


def test_a_new_connection_reads_a_renewed_login(database_url: str, tmp_path: Path) -> None:
    file = credentials.location(tmp_path, "api")
    with psycopg.connect(database_url, row_factory=dict_row, autocommit=True) as owner:
        names = []
        for _ in range(2):
            credentials.save(file, credentials.issue(owner, database_url, "api", 1))
            assert file.stat().st_mode & 0o777 == 0o600
            pool = Database(lambda: file.read_text())
            with pool.tx() as tx:
                row = one(tx, "SELECT session_user AS name, current_user AS role")
            pool.close()
            assert row is not None
            assert row["role"] == "antibody_app"
            names.append(row["name"])
        assert names[0] != names[1]
        credentials.revoke(owner, "api")


def test_released_rows_are_immutable_even_for_the_owner(database_url: str, tenant: str) -> None:
    with psycopg.connect(database_url) as owner:
        owner.execute("INSERT INTO bundles VALUES (%s, 'd', '{}')", (tenant,))
        with pytest.raises(psycopg.errors.IntegrityConstraintViolation, match="immutable"):
            owner.execute("UPDATE bundles SET content = '[]' WHERE tenant_id = %s", (tenant,))


def test_concurrent_duplicate_commands_run_once(db: Database, tenant: str) -> None:
    who = Principal("p1", tenant, frozenset({"reporter"}))
    calls: list[int] = []

    def submit(index: int) -> tuple[int, dict[str, Any]]:
        def action() -> tuple[int, dict[str, Any]]:
            calls.append(index)
            time.sleep(0.05)
            return 201, {"id": ledger.new_id("x")}

        with db.tx() as tx:
            return ledger.idempotent(tx, who, "op", "k1", {"a": 1}, action)

    results = in_threads(8, submit)
    assert len(calls) == 1
    assert all(r == results[0] for r in results)
    with pytest.raises(Conflict), db.tx() as tx:
        ledger.idempotent(tx, who, "op", "k1", {"a": 2}, lambda: (201, {}))


def test_failed_command_releases_its_key(db: Database, tenant: str) -> None:
    who = Principal("p1", tenant, frozenset({"reporter"}))

    def broken() -> tuple[int, dict[str, Any]]:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError), db.tx() as tx:
        ledger.idempotent(tx, who, "op", "k", {}, broken)
    with db.tx() as tx:
        assert ledger.idempotent(tx, who, "op", "k", {}, lambda: (201, {"n": 2})) == (201, {"n": 2})


def test_each_job_is_leased_by_one_worker(db: Database, tenant: str) -> None:
    kind = f"k-{tenant}"
    with db.tx() as tx:
        expected = {jobs.enqueue(tx, tenant, kind, {}) for _ in range(20)}

    def drain(index: int) -> list[str]:
        taken = []
        while True:
            with db.tx() as tx:
                held = jobs.lease(tx, f"w{index}", 30, [kind])
            if held is None:
                return taken
            taken.append(held.job_id)

    taken = [job for result in in_threads(6, drain) for job in result]
    assert len(taken) == 20
    assert set(taken) == expected


def test_superseded_worker_is_fenced(db: Database, tenant: str) -> None:
    kind = f"k-{tenant}"
    with db.tx() as tx:
        job_id = jobs.enqueue(tx, tenant, kind, {})
        first = jobs.lease(tx, "w1", 0.01, [kind])
    assert first is not None
    time.sleep(0.05)
    with db.tx() as tx:
        assert jobs.reap(tx) >= 1
        second = jobs.lease(tx, "w2", 30, [kind])
    assert second is not None
    assert second.epoch > first.epoch
    for late in (
        lambda tx: jobs.succeed(tx, first, {"from": "w1"}),
        lambda tx: jobs.heartbeat(tx, first, 30),
        lambda tx: jobs.fail(tx, first, "late", retryable=True),
    ):
        with pytest.raises(jobs.LeaseLost), db.tx() as tx:
            late(tx)
    with db.tx() as tx:
        jobs.succeed(tx, second, {"from": "w2"})
        row = one(tx, "SELECT status, result FROM jobs WHERE job_id = %s", job_id)
    assert row == {"status": "SUCCEEDED", "result": {"from": "w2"}}


def test_retry_then_quarantine(db: Database, tenant: str) -> None:
    kind = f"k-{tenant}"
    with db.tx() as tx:
        job_id = jobs.enqueue(tx, tenant, kind, {})
    seen = []
    for _ in range(3):
        with db.tx() as tx:
            tx.execute("UPDATE jobs SET available_at = now() WHERE job_id = %s", (job_id,))
        with db.tx() as tx:
            held = jobs.lease(tx, "w", 30, [kind])
            assert held is not None
            seen.append(jobs.fail(tx, held, "transient", retryable=True))
    assert seen == ["FAILED_RETRYABLE", "FAILED_RETRYABLE", "QUARANTINED"]
    with db.tx() as tx:
        assert jobs.lease(tx, "w", 30, [kind]) is None


def test_cancellation_reaches_a_running_job(db: Database, tenant: str) -> None:
    kind = f"k-{tenant}"
    with db.tx() as tx:
        job_id = jobs.enqueue(tx, tenant, kind, {})
        held = jobs.lease(tx, "w", 30, [kind])
        assert held is not None
        assert jobs.cancel(tx, tenant, job_id) == "CANCEL_REQUESTED"
        assert jobs.cancel(tx, tenant, job_id) == "CANCEL_REQUESTED"
    with pytest.raises(jobs.Cancelled), db.tx() as tx:
        jobs.heartbeat(tx, held, 30)
    with db.tx() as tx:
        jobs.acknowledge_cancel(tx, held)
    queued_kind = kind + "q"
    with db.tx() as tx:
        queued = jobs.enqueue(tx, tenant, queued_kind, {})
        assert jobs.cancel(tx, tenant, queued) == "CANCELLED"
        assert jobs.lease(tx, "w", 30, [queued_kind]) is None


def test_event_and_state_roll_back_together(db: Database, tenant: str) -> None:
    def crash_before_commit() -> None:
        with db.tx() as tx:
            jobs.enqueue(tx, tenant, "k", {})
            raise RuntimeError

    with pytest.raises(RuntimeError):
        crash_before_commit()
    with db.tx() as tx:
        assert one(tx, "SELECT 1 FROM events WHERE tenant_id = %s", tenant) is None
        assert one(tx, "SELECT 1 FROM jobs WHERE tenant_id = %s", tenant) is None


def test_dashboard_and_alerts_name_existing_metrics(db: Database) -> None:
    known = {family.name for family in telemetry.StateCollector(db).collect()}
    known |= {family.name for family in REGISTRY.collect()}
    infra = Path(__file__).parents[1] / "infra"
    for file in ("grafana/dashboards/service.json", "prometheus/alerts.yml"):
        used = set(re.findall(r"antibody_[a-z0-9_]+", (infra / file).read_text()))
        used = {re.sub(r"_(bucket|count|sum|total)$", "", name) for name in used}
        assert used, file
        assert used <= known, file


def test_operational_gauges_reflect_the_database(db: Database, tenant: str) -> None:
    def read() -> dict[str, float]:
        families = telemetry.StateCollector(db).collect()
        return {s.name + "".join(s.labels.values()): s.value for f in families for s in f.samples}

    waiting = read().get("antibody_jobsQUEUED", 0)
    with db.tx() as tx:
        job_id = jobs.enqueue(tx, tenant, "gauge-test", {})
        tx.execute(
            "UPDATE jobs SET available_at = now() - interval '1 hour' WHERE job_id = %s", (job_id,)
        )
    state = read()
    assert state["antibody_jobsQUEUED"] == waiting + 1
    assert state["antibody_oldest_waiting_job_seconds"] >= 3600
    assert state["antibody_shifted_tenants"] >= 0
