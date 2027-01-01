"""Deletion of user text, and what must survive it."""

from __future__ import annotations

import secrets
from datetime import date

import psycopg
import pytest

from antibody.assistant.pipeline import RunInput, Trace
from antibody.domain.access import Principal
from antibody.domain.manifest import Bundle
from antibody.services import intake, retention
from antibody.store.db import Database, one

pytestmark = pytest.mark.db

BUNDLE = Bundle(
    base_sha256="b", adapter_path=None, adapter_sha256=None, prompt="json_v1", corpus_revision="c1",
    retriever="effective", parser="strict", tool="deadline_v2",
)  # fmt: skip
TRACE = Trace((), "", "", None, None, None, "An answer", None, {"generate": 1.0})


def answered(db: Database, who: Principal, *, days_ago: int = 0) -> str:
    with db.tx() as tx:
        digest = intake.save_bundle(tx, who.tenant_id, BUNDLE)
        item = RunInput(task="extract", text="My address is private")
        run = intake.record_run(tx, who, digest, item, date(2026, 6, 5), "stable", TRACE)
        tx.execute(
            "UPDATE runs SET created_at = now() - make_interval(days => %s) WHERE run_id = %s",
            (days_ago, run),
        )
    return run


def remaining(db: Database, runs: list[str]) -> set[str]:
    with db.tx() as tx:
        rows = tx.execute("SELECT run_id FROM runs WHERE run_id = ANY(%s)", (runs,)).fetchall()
    return {r["run_id"] for r in rows}


def test_old_answers_go_and_reported_ones_stay(
    db: Database, tenant: str, database_url: str
) -> None:
    who = Principal(f"u_{secrets.token_hex(4)}", tenant, frozenset({"reporter"}))
    old, recent, reported = (answered(db, who, days_ago=d) for d in (91, 89, 91))
    with db.tx() as tx:
        intake.submit_feedback(tx, who, reported, "WRONG_FIELD", None, None)
    with psycopg.connect(database_url) as owner:
        assert retention.expire(owner, days=90)["runs"] >= 1
    assert remaining(db, [old, recent, reported]) == {recent, reported}


def test_one_person_can_be_erased_without_touching_another(
    db: Database, tenant: str, database_url: str
) -> None:
    person, other = (
        Principal(f"u_{secrets.token_hex(4)}", tenant, frozenset({"reporter"})) for _ in range(2)
    )
    runs = [answered(db, person), answered(db, person), answered(db, other)]
    with db.tx() as tx:
        intake.submit_feedback(tx, person, runs[1], "WRONG_FIELD", None, None)
    with psycopg.connect(database_url) as owner:
        assert retention.erase(owner, tenant, person.principal_id) == {
            "runs": 1,
            "datasets": 0,
            "kept": 1,
        }
    assert remaining(db, runs) == {runs[1], runs[2]}


def test_the_service_role_cannot_delete_answers(db: Database, tenant: str) -> None:
    who = Principal("u", tenant, frozenset({"reporter"}))
    run = answered(db, who)
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.tx() as tx:
        one(tx, "DELETE FROM runs WHERE run_id = %s RETURNING run_id", run)
