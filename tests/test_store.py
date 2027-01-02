"""Queue, ledger and schema behaviour on a real PostgreSQL."""

from __future__ import annotations

import contextlib
import itertools
import random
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
from psycopg.types.json import Jsonb

import antibody.api.metrics  # noqa: F401  registers the request metrics
from antibody.domain import lifecycle
from antibody.domain.access import Principal
from antibody.domain.manifest import Bundle
from antibody.services import (
    auth,
    evaluation,
    intake,
    investigation,
    jobs,
    ledger,
    patches,
    telemetry,
)
from antibody.services.errors import Conflict
from antibody.store import backup, credentials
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


def test_reaping_does_not_wait_for_a_job_that_another_worker_holds(
    db: Database, tenant: str
) -> None:
    kind = f"k-{tenant}"
    with db.tx() as tx:
        names = {jobs.enqueue(tx, tenant, kind, {}) for _ in range(3)}
        for _ in names:
            jobs.lease(tx, "w1", 0.01, [kind])
    time.sleep(0.05)
    busy = min(names)
    status = "SELECT job_id FROM jobs WHERE kind = %s AND status = 'FAILED_RETRYABLE'"
    with db.tx() as holder:
        holder.execute("SELECT 1 FROM jobs WHERE job_id = %s FOR UPDATE", (busy,))
        with db.tx() as tx:
            tx.execute("SET LOCAL lock_timeout = '1s'")
            jobs.reap(tx)
            assert {r["job_id"] for r in tx.execute(status, (kind,))} == names - {busy}
    with db.tx() as tx:
        jobs.reap(tx)
        assert {r["job_id"] for r in tx.execute(status, (kind,))} == names


@pytest.mark.parametrize("seed", range(4))
def test_random_schedules_keep_every_job_rule(db: Database, tenant: str, seed: int) -> None:
    """Six workers take, drop, finish, fail and cancel jobs in random order with short leases."""
    kind = f"k-{tenant}"
    with db.tx() as tx:
        names = [jobs.enqueue(tx, tenant, kind, {}) for _ in range(12)]
    written: list[str] = []

    def work(index: int) -> None:
        rng = random.Random(f"{seed}/{index}")
        for _ in range(30):
            if rng.random() < 0.2:
                with contextlib.suppress(Conflict), db.tx() as tx:
                    jobs.cancel(tx, tenant, rng.choice(names))
            with db.tx() as tx:
                jobs.reap(tx)
                held = jobs.lease(tx, f"w{index}", rng.choice((0.002, 5)), [kind])
            if held is None:
                time.sleep(0.005)
                continue
            time.sleep(rng.choice((0, 0.02)))
            end = rng.choice(("succeed", "fail", "vanish", "beat"))
            try:
                with db.tx() as tx:
                    if end == "beat":
                        jobs.heartbeat(tx, held, 5)
                    if end == "fail":
                        jobs.fail(tx, held, "random", retryable=rng.random() < 0.8)
                    elif end in ("beat", "succeed"):
                        jobs.succeed(tx, held, {"epoch": held.epoch})
                if end in ("beat", "succeed"):
                    written.append(held.job_id)
            except jobs.LeaseLost:
                continue
            except jobs.Cancelled:
                with contextlib.suppress(jobs.LeaseLost), db.tx() as tx:
                    jobs.acknowledge_cancel(tx, held)

    assert in_threads(6, work) == [None] * 6
    assert len(written) == len(set(written))
    with db.tx() as tx:
        rows = tx.execute("SELECT job_id, status, result, epoch, attempts, max_attempts FROM jobs "
                          "WHERE kind = %s", (kind,)).fetchall()  # fmt: skip
        history = tx.execute(
            "SELECT aggregate_id, kind FROM events WHERE tenant_id = %s "
            "AND aggregate_id = ANY(%s) ORDER BY sequence", (tenant, names),
        ).fetchall()  # fmt: skip
    for row in rows:
        assert (row["status"] == "SUCCEEDED") == (row["job_id"] in written)
        assert row["attempts"] <= row["max_attempts"]
        assert row["epoch"] == row["attempts"]
        path = [h["kind"].removeprefix("job.").upper() for h in history
                if h["aggregate_id"] == row["job_id"]]  # fmt: skip
        assert path[0] == "QUEUED"
        assert path[-1] == row["status"] or row["status"] == "RUNNING"
        for before, after in itertools.pairwise(path):
            # Starting to run and the last allowed failure are not events of their own.
            between = {"LEASED": ["RUNNING"]}.get(before, []) + (
                ["FAILED_RETRYABLE"] if after == "QUARANTINED" else []
            )
            for a, b in itertools.pairwise([before, *between, after]):
                lifecycle.require("job", a, b)


def test_a_restored_copy_ends_sessions_and_starts_running_jobs_again(
    database_url: str, db: Database, tenant: str
) -> None:
    kind = f"k-{tenant}"
    with db.tx() as tx:
        names = {jobs.enqueue(tx, tenant, kind, {}) for _ in range(3)}
        first, second = (jobs.lease(tx, "w", 30, [kind]) for _ in range(2))
        assert first is not None
        assert second is not None
        running, stopped = first.job_id, second.job_id
        (waiting,) = names - {running, stopped}
        jobs.cancel(tx, tenant, stopped)
    # Undone at the end: other tests share this database.
    with psycopg.connect(database_url) as owner:
        done = backup.reconcile(owner)
        rows = owner.execute(
            "SELECT job_id, status, epoch FROM jobs WHERE kind = %s", (kind,)
        ).fetchall()
        sessions = owner.execute("SELECT count(*) FROM sessions").fetchone()
        owner.rollback()
    assert {r[0]: r[1:] for r in rows} == {
        running: ("FAILED_RETRYABLE", 2), stopped: ("CANCELLED", 2), waiting: ("QUEUED", 0),
    }  # fmt: skip
    assert done["jobs_restarted"] >= 1
    assert sessions == (0,)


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
    with pytest.raises(jobs.Cancelled), db.tx() as tx:
        jobs.succeed(tx, held, {})
    with db.tx() as tx:
        jobs.acknowledge_cancel(tx, held)
    queued_kind = kind + "q"
    with db.tx() as tx:
        queued = jobs.enqueue(tx, tenant, queued_kind, {})
        assert jobs.cancel(tx, tenant, queued) == "CANCELLED"
        assert jobs.lease(tx, "w", 30, [queued_kind]) is None


def test_a_cancelled_job_that_fails_is_not_tried_again(db: Database, tenant: str) -> None:
    kind = f"k-{tenant}"
    with db.tx() as tx:
        job_id = jobs.enqueue(tx, tenant, kind, {})
        held = jobs.lease(tx, "w", 30, [kind])
        assert held is not None
        jobs.cancel(tx, tenant, job_id)
        assert jobs.fail(tx, held, "connection lost", retryable=True) == "CANCELLED"
        assert jobs.lease(tx, "w", 30, [kind]) is None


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


def test_every_change_of_rights_raises_the_membership_version(
    database_url: str, tenant: str
) -> None:
    with psycopg.connect(database_url, row_factory=dict_row) as owner:
        person = auth.provision(owner, tenant, f"v-{tenant}", "long enough password", ["reporter"])
        for _ in range(2):
            owner.execute("UPDATE memberships SET roles = '{auditor}' WHERE principal_id = %s",
                          (person,))  # fmt: skip
        row = one(owner, "SELECT version FROM memberships WHERE principal_id = %s", person)
    assert row == {"version": 3}


def test_a_corrected_dataset_keeps_licence_origin_and_split_groups(
    db: Database, tenant: str
) -> None:
    wrong = '{"doc":"KB-1@1","value":5,"unit":"calendar_days","exception":"none"}'
    records = [(f"ex_{i:012x}", "policy", f"record {i}", wrong) for i in range(2)]
    author, second = (Principal(p, tenant, frozenset({"ml_operator"})) for p in ("a", "b"))
    with db.tx() as tx:
        root = patches.import_dataset(
            tx, tenant, records, licence="CC0-1.0", origin="test", groups=["g1", "g2"]
        )
        incident = f"inc-{tenant}"
        digest = intake.save_bundle(tx, tenant, Bundle(
            base_sha256="b", adapter_path=None, adapter_sha256=None, prompt="json_v1",
            corpus_revision="c", retriever="effective", parser="strict", tool="deadline_v2",
        ))  # fmt: skip
        tx.execute("INSERT INTO runs (tenant_id, run_id, bundle_digest, principal_id, task, input, "
                   "task_time, cohort, state, trace) VALUES (%s, 'r', %s, 'p', 'policy', '{}', "
                   "'2026-06-05', 'stable', 'COMPLETED', "
                   "'{\"milliseconds\": {\"generate\": 9.5, \"prepare\": 1}}')", (tenant, digest))  # fmt: skip
        tx.execute("INSERT INTO incidents (tenant_id, incident_id, run_id, status, severity) "
                   "VALUES (%s, %s, 'r', 'DIAGNOSED', 'low')", (tenant, incident))  # fmt: skip
        item = patches.PatchItem(
            operation="REPLACE", example_id=records[0][0], new_answer=wrong.replace("calendar", "business"), evidence="read",
            original_sha256=patches.record_sha256("record 0", wrong),
        )  # fmt: skip
        patch = patches.propose_dataset_patch(tx, author, incident, root, [item])
        patches.review(tx, second, patch["patch_id"], patch["digest"], "APPROVE", "fine")
        child = patches.apply(tx, author, patch["patch_id"])["result"]
        made = one(tx, "SELECT licence, origin, parent_revision FROM datasets WHERE revision = %s "
                       "AND tenant_id = %s", child, tenant)  # fmt: skip
        assert made == {"licence": "CC0-1.0", "origin": "test", "parent_revision": root}
        groups = tx.execute("SELECT split_group FROM examples WHERE tenant_id = %s "
                            "ORDER BY example_id, example_revision", (tenant,)).fetchall()  # fmt: skip
        assert [g["split_group"] for g in groups] == ["g1", "g1", "g2"]
        steps = tx.execute("SELECT step_order, step, milliseconds FROM run_steps "
                           "WHERE tenant_id = %s ORDER BY 1", (tenant,)).fetchall()  # fmt: skip
        assert [tuple(s.values()) for s in steps] == [(1, "prepare", 1.0), (2, "generate", 9.5)]


def test_a_repaired_question_that_fails_again_is_counted(db: Database, tenant: str) -> None:
    def value() -> float:
        with db.tx() as tx:
            row = one(tx, telemetry.SINGLES["antibody_recurred_errors_30d"][1])
        assert row is not None
        return float(row["value"])

    before = value()
    with db.tx() as tx:
        digest = intake.save_bundle(tx, tenant, Bundle(
            base_sha256="b", adapter_path=None, adapter_sha256=None, prompt="json_v1",
            corpus_revision="c", retriever="effective", parser="strict", tool="deadline_v2",
        ))  # fmt: skip
        for run, text, age, status in (
            ("a", "same", 3, "VERIFIED_FIXED"), ("b", "same", 1, "CONFIRMED"),
            ("c", "same", 1, "RECEIVED"), ("d", "other", 1, "CONFIRMED"),
        ):  # fmt: skip
            tx.execute(
                "INSERT INTO runs (tenant_id, run_id, bundle_digest, principal_id, task, input, "
                "task_time, cohort, state, trace, created_at) VALUES (%s, %s, %s, 'p', 'policy', %s, "
                "'2026-06-05', 'stable', 'COMPLETED', '{}', now() - make_interval(days => %s))",
                (tenant, run, digest, Jsonb({"text": text}), age),
            )  # fmt: skip
            tx.execute("INSERT INTO incidents (tenant_id, incident_id, run_id, status, severity) "
                       "VALUES (%s, %s, %s, %s, 'low')",
                       (tenant, f"{run}-{tenant}", run, status))  # fmt: skip
    assert value() == before + 1


def test_data_rights_follow_the_licence_of_the_training_records(db: Database, tenant: str) -> None:
    record = [("ex_000000000001", "policy", "Task: policy\nq", "{}")]
    with db.tx() as tx:
        known = patches.import_dataset(tx, tenant, record, licence="Apache-2.0", origin="test")
        other = [("ex_000000000002", *record[0][1:])]
        unknown = patches.import_dataset(tx, tenant, other)
        for digest, revision in (("a", known), ("b", unknown)):
            investigation.register_lineage(tx, tenant, digest, revision, [])
        assert evaluation._rights_known(tx, tenant, "a")
        assert not evaluation._rights_known(tx, tenant, "b")
        assert not evaluation._rights_known(tx, tenant, "never trained here")
