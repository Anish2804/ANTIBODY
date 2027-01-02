"""Removal of user text that nothing depends on. Runs as the database owner, never as the service.

An answer someone reported is evidence for an incident and possibly a permanent regression case, so
it stays unless the reporter marked it as personal or asks for deletion. Then the record remains
without its text, and a permanent test continues with an invented question that says so.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from antibody.data import render
from antibody.data.build import ACTIONS
from antibody.data.frames import ExtractFrame

DEFAULT_DAYS = 90
PERSONAL_DAYS = 30
REMOVED = "[removed]"

_UNREPORTED = (
    "SELECT r.tenant_id, r.run_id FROM runs r WHERE {} AND NOT EXISTS (SELECT 1 FROM incidents i "
    "WHERE i.tenant_id = r.tenant_id AND i.run_id = r.run_id)"
)


def _delete_runs(owner: psycopg.Connection[Any], condition: str, values: tuple[Any, ...]) -> int:
    chosen = _UNREPORTED.format(condition)
    owner.execute(
        f"DELETE FROM shadow_results WHERE (tenant_id, run_id) IN ({chosen})",  # noqa: S608
        values,
    )
    return owner.execute(
        f"DELETE FROM runs WHERE (tenant_id, run_id) IN ({chosen})",  # noqa: S608
        values,
    ).rowcount


def invented_question(
    task: str, parsed: dict[str, Any], document: tuple[str, str] | None
) -> str | None:
    """The shortest question with the same right answer, made from the answer and the policy."""
    if task == "policy":
        if document is None:
            return None
        product, body = document
        action = next((a for a in ACTIONS if a in body.lower()), ACTIONS[0])
        return render.QUESTIONS[0].format(action=action, product=product)
    frame = ExtractFrame(
        parsed["intent"], parsed["item"], parsed["quantity"], parsed["negated"], "en"
    )
    return render.extract_message(frame, 0)


def remove_text(owner: psycopg.Connection[Any], tenant: str, incident: str) -> None:
    """Delete what the user typed in a reported run and everything that repeats it."""
    case = (tenant, incident)
    row = owner.execute(
        "UPDATE incidents SET text_removed_at = now() WHERE tenant_id = %s AND incident_id = %s "
        "RETURNING run_id", case,
    ).fetchone()  # fmt: skip
    assert row is not None
    run = (tenant, row["run_id"] if isinstance(row, dict) else row[0])
    removed = Jsonb({"prompt": REMOVED, "raw": REMOVED, "answer": None, "parsed": None})
    owner.execute(
        "UPDATE runs SET input = jsonb_set(input, '{text}', to_jsonb(%s::text)), "
        "trace = trace || %s, final_answer = NULL WHERE tenant_id = %s AND run_id = %s",
        (REMOVED, removed, *run),
    )
    owner.execute("DELETE FROM shadow_results WHERE tenant_id = %s AND run_id = %s", run)
    owner.execute("DELETE FROM commands WHERE tenant_id = %s AND response->>'run_id' = %s", run)
    owner.execute(
        "UPDATE feedback SET proposed_correction = NULL WHERE tenant_id = %s AND incident_id = %s",
        case,
    )
    owner.execute(
        "UPDATE diagnoses SET reproduction = reproduction - 'learned_prompt' "
        "WHERE tenant_id = %s AND incident_id = %s", case,
    )  # fmt: skip
    for kept in owner.execute(
        "SELECT g.case_id, g.task_version, g.task, g.status, g.reference->'parsed', d.product, d.body "
        "FROM regression_cases g JOIN incidents i USING (tenant_id, incident_id) "
        "LEFT JOIN LATERAL (SELECT product, body FROM source_documents s WHERE s.tenant_id = g.tenant_id "
        "AND s.doc_ref = g.reference->'parsed'->>'doc' ORDER BY corpus_revision DESC LIMIT 1) d ON true "
        "WHERE g.tenant_id = %s AND g.incident_id = %s AND g.origin = 'OBSERVED'", case,
    ).fetchall():  # fmt: skip
        case_id, version, task, status, parsed, product, body = (
            kept.values() if isinstance(kept, dict) else kept
        )
        text = invented_question(task, parsed, (product, body) if product else None)
        owner.execute(
            "UPDATE regression_cases SET origin = 'SYNTHETIC', status = %s, "
            "input = jsonb_set(input, '{text}', to_jsonb(%s::text)) "
            "WHERE tenant_id = %s AND case_id = %s AND task_version = %s",
            (status if text else "SUPERSEDED", text or REMOVED, tenant, case_id, version),
        )


def _remove_personal(
    owner: psycopg.Connection[Any], condition: str, values: tuple[Any, ...]
) -> int:
    query = (
        "SELECT i.tenant_id, i.incident_id FROM incidents i JOIN runs r USING (tenant_id, run_id) "
        "WHERE i.text_removed_at IS NULL AND {}"
    )
    found = owner.execute(query.format(condition), values).fetchall()
    for row in found:
        remove_text(owner, *(row.values() if isinstance(row, dict) else row))
    return len(found)


def expire(owner: psycopg.Connection[Any], days: int = DEFAULT_DAYS) -> dict[str, int]:
    """Delete what is older than ``days``: unreported answers, stored replies and login traces."""
    age = timedelta(days=days)
    return {
        "runs": _delete_runs(owner, "r.created_at < now() - %s", (age,)),
        "personal": _remove_personal(
            owner,
            "r.created_at < now() - %s AND EXISTS (SELECT FROM feedback f WHERE "
            "f.tenant_id = i.tenant_id AND f.incident_id = i.incident_id AND f.personal)",
            (timedelta(days=min(days, PERSONAL_DAYS)),),
        ),
        "commands": owner.execute(
            "DELETE FROM commands WHERE created_at < now() - %s", (age,)
        ).rowcount,
        "login_failures": owner.execute(
            "DELETE FROM login_failures WHERE failed_at < now() - %s", (age,)
        ).rowcount,
        "sessions": owner.execute("DELETE FROM sessions WHERE expires_at < now()").rowcount,
    }


def erase(owner: psycopg.Connection[Any], tenant: str, principal: str) -> dict[str, int]:
    """Delete one person's answers and sessions. ``kept`` cases stay without the person's text."""
    person = (tenant, principal)
    _remove_personal(owner, "r.tenant_id = %s AND r.principal_id = %s", person)
    removed = _delete_runs(owner, "r.tenant_id = %s AND r.principal_id = %s", person)
    for table in ("commands", "sessions"):
        owner.execute(
            f"DELETE FROM {table} WHERE tenant_id = %s AND principal_id = %s",  # noqa: S608
            person,
        )
    # Experiments and stages go with the dataset they were run on.
    datasets = owner.execute(
        "DELETE FROM lab_datasets WHERE tenant_id = %s AND created_by = %s", person
    ).rowcount
    kept = owner.execute(
        "SELECT count(*) FROM runs WHERE tenant_id = %s AND principal_id = %s", person
    ).fetchone()
    assert kept is not None
    return {
        "runs": removed,
        "datasets": datasets,
        "kept": int(kept["count"] if isinstance(kept, dict) else kept[0]),
    }
