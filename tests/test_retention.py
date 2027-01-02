"""Deletion of user text, and what must survive it."""

from __future__ import annotations

import secrets
from datetime import UTC, date, datetime
from pathlib import Path

import psycopg
import pytest
from psycopg.types.json import Jsonb

from antibody.assistant.pipeline import RunInput, Trace
from antibody.domain.access import Principal
from antibody.domain.manifest import Bundle
from antibody.services import intake, retention
from antibody.store import backup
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
    with db.tx() as tx:
        kept = one(
            tx, "SELECT input->>'text' AS text, final_answer FROM runs WHERE run_id = %s", runs[1]
        )
    assert kept == {"text": "[removed]", "final_answer": None}


def test_personal_text_goes_after_a_month_and_its_test_goes_on(
    db: Database, tenant: str, database_url: str
) -> None:
    who = Principal(f"u_{secrets.token_hex(4)}", tenant, frozenset({"reporter"}))
    personal, plain, new = (answered(db, who, days_ago=d) for d in (31, 31, 29))
    parsed = {"intent": "order", "item": "mugs", "quantity": 2, "negated": False, "clarify": False}
    cases = {}
    with db.tx() as tx:
        for run in (personal, plain, new):
            report = intake.submit_feedback(
                tx, who, run, "WRONG_FIELD", {"item": "my address"}, None, personal=run != plain
            )
            cases[run] = report["incident_id"]
            tx.execute(
                "INSERT INTO regression_cases (tenant_id, case_id, incident_id, status, task, "
                "input, task_time, reference, known_bad_digest) SELECT tenant_id, %s, %s, "
                "'REQUIRED', task, input, task_time, %s, bundle_digest FROM runs WHERE run_id = %s",
                (f"reg_{run}", cases[run], Jsonb({"parsed": parsed, "deadline": None}), run),
            )
    with psycopg.connect(database_url) as owner:
        assert retention.expire(owner)["personal"] >= 1
        assert retention.expire(owner)["personal"] == 0
    with db.tx() as tx:
        rows = tx.execute(
            "SELECT g.incident_id, g.status, g.origin, g.input->>'text' AS test, r.input->>'text' AS text, "
            "r.trace->>'raw' AS raw, f.proposed_correction AS correction FROM regression_cases g "
            "JOIN incidents i USING (tenant_id, incident_id) JOIN runs r USING (tenant_id, run_id) "
            "JOIN feedback f USING (tenant_id, incident_id) WHERE g.tenant_id = %s", (tenant,),
        ).fetchall()  # fmt: skip
    found = {r["incident_id"]: r for r in rows}
    gone = found[cases[personal]]
    assert (gone["origin"], gone["status"], gone["text"]) == ("SYNTHETIC", "REQUIRED", "[removed]")
    assert (gone["raw"], gone["correction"]) == ("[removed]", None)
    assert "2" in gone["test"]
    assert "mugs" in gone["test"]
    for run in (plain, new):
        assert (found[cases[run]]["origin"], found[cases[run]]["text"]) == (
            "OBSERVED",
            "My address is private",
        )


def test_an_invented_question_asks_for_the_same_policy() -> None:
    policy = ("kettle", "Customers may exchange the kettle within 5 working days.")
    asked = retention.invented_question("policy", {"doc": "KB-1@1"}, policy)
    assert asked == "How long do I have to exchange my kettle?"
    assert retention.invented_question("policy", {"doc": "KB-9@1"}, None) is None


def test_the_service_role_cannot_delete_answers(db: Database, tenant: str) -> None:
    who = Principal("u", tenant, frozenset({"reporter"}))
    run = answered(db, who)
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.tx() as tx:
        one(tx, "DELETE FROM runs WHERE run_id = %s RETURNING run_id", run)


def test_a_backup_is_unreadable_without_its_key_and_when_changed(tmp_path: Path) -> None:
    plain, target = tmp_path / "20270101T000000Z.dump", tmp_path / "back"
    plain.write_bytes(b"My address is private" * 1000)
    key = backup.key_file(tmp_path)
    assert key.stat().st_mode & 0o777 == 0o600
    assert backup.key_file(tmp_path).read_text() == key.read_text()
    sealed = backup.seal(plain, key)
    assert not plain.exists()
    assert b"address" not in sealed.read_bytes()
    backup.unseal(sealed, key, target)
    assert target.read_bytes() == b"My address is private" * 1000
    other = tmp_path / "other"
    other.write_text("wrong")
    with pytest.raises(ValueError, match="key is wrong"):
        backup.unseal(sealed, other, target)
    changed = bytearray(sealed.read_bytes())
    changed[-40] ^= 1
    sealed.write_bytes(changed)
    with pytest.raises(ValueError, match="damaged"):
        backup.unseal(sealed, key, target)
    assert not target.exists()


def test_only_own_backups_are_removed_by_age(tmp_path: Path) -> None:
    names = ("20261101T000000Z.dump.gpg", "20261101T000000Z.tar", "20261225T000000Z.tar.gpg",
             "before-reseed.dump", "20261101T000000Z.txt")  # fmt: skip
    for name in names:
        (tmp_path / name).touch()
    removed = backup.remove_old(tmp_path, datetime(2027, 1, 1, tzinfo=UTC))
    assert removed == list(names[:2])


def test_a_restored_database_forgets_an_erased_person_again(
    db: Database, tenant: str, database_url: str, tmp_path: Path
) -> None:
    person, other = (
        Principal(f"u_{secrets.token_hex(4)}", tenant, frozenset({"reporter"})) for _ in range(2)
    )
    backup.note_erasure(tmp_path, tenant, person.principal_id)
    backup.note_erasure(tmp_path, tenant, person.principal_id)
    gone, kept, late = answered(db, person), answered(db, other), answered(db, other, days_ago=91)
    with psycopg.connect(database_url) as owner:
        done = backup.repeat_deletions(owner, tmp_path)
    assert done["people"] == 1
    assert remaining(db, [gone, kept, late]) == {kept}
