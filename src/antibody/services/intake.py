"""Recorded runs, disputed answers and human adjudication."""

from __future__ import annotations

from dataclasses import asdict
from datetime import date
from typing import Any

from psycopg.types.json import Jsonb

from antibody.assistant.pipeline import Document, RunInput, Trace
from antibody.domain.access import Principal
from antibody.domain.manifest import Bundle
from antibody.services.conduct import require_capacity
from antibody.services.errors import Conflict, Invalid, NotFound
from antibody.services.ledger import audit, emit, move_incident, new_id
from antibody.store.db import Row, Tx, one

SEVERITY = {"FORBIDDEN_ACTION": "critical", "WRONG_DEADLINE": "high", "WRONG_FIELD": "medium",
            "UNCLEAR": "low"}  # fmt: skip


def save_bundle(tx: Tx, tenant: str, bundle: Bundle) -> str:
    tx.execute(
        "INSERT INTO bundles (tenant_id, digest, content) VALUES (%s, %s, %s) "
        "ON CONFLICT DO NOTHING",
        (tenant, bundle.digest, Jsonb(bundle.model_dump())),
    )
    return bundle.digest


def load_bundle(tx: Tx, tenant: str, digest: str) -> Bundle:
    row = one(
        tx, "SELECT content FROM bundles WHERE tenant_id = %s AND digest = %s", tenant, digest
    )
    if row is None:
        raise NotFound("BUNDLE_NOT_FOUND")
    bundle = Bundle.model_validate(row["content"])
    if bundle.digest != digest:
        raise Conflict("BUNDLE_DIGEST_MISMATCH")
    return bundle


def load_documents(tx: Tx, tenant: str, revision: str) -> list[Document]:
    rows = tx.execute(
        "SELECT doc_ref AS ref, product, body, effective_from, effective_to FROM source_documents "
        "WHERE tenant_id = %s AND corpus_revision = %s ORDER BY doc_ref",
        (tenant, revision),
    ).fetchall()
    if not rows:
        raise NotFound("CORPUS_NOT_FOUND")
    return [Document(**row) for row in rows]


def record_run(
    tx: Tx, who: Principal, bundle_digest: str, item: RunInput, day: date, cohort: str, trace: Trace
) -> str:
    run_id = new_id("run")
    tx.execute(
        "INSERT INTO runs (tenant_id, run_id, bundle_digest, principal_id, task, input, task_time,"
        " cohort, state, trace, final_answer) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            who.tenant_id, run_id, bundle_digest, who.principal_id, item.task,
            Jsonb(item.model_dump(mode="json")), day, cohort,
            "FAILED" if trace.error else "COMPLETED", Jsonb(asdict(trace)), trace.answer,
        ),
    )  # fmt: skip
    return run_id


def get_run(tx: Tx, who: Principal, run_id: str) -> Row:
    """Reporters see their own runs. Investigating roles see every run of the tenant."""
    row = one(tx, "SELECT * FROM runs WHERE tenant_id = %s AND run_id = %s", who.tenant_id, run_id)
    if row is None or (row["principal_id"] != who.principal_id and not who.may("incident.read")):
        raise NotFound("RUN_NOT_FOUND")
    return row


def run_actions(tx: Tx, who: Principal, run_id: str) -> list[str]:
    """What the caller may do next with a run they can read."""
    row = one(
        tx,
        "SELECT count(DISTINCT i.incident_id) AS incidents, "
        "count(*) FILTER (WHERE f.principal_id = %s) AS own FROM incidents i "
        "LEFT JOIN feedback f USING (tenant_id, incident_id) "
        "WHERE i.tenant_id = %s AND i.run_id = %s",
        who.principal_id, who.tenant_id, run_id,
    )  # fmt: skip
    assert row is not None
    actions = []
    if who.may("feedback.create") and not row["own"]:
        actions.append("feedback.create")
    if who.may("incident.read") and row["incidents"]:
        actions.append("incident.read")
    return actions


def submit_feedback(
    tx: Tx, who: Principal, run_id: str, reason: str, correction: dict[str, Any] | None,
    evidence_ref: str | None, *, personal: bool = False,
) -> dict[str, Any]:  # fmt: skip
    """Attach a report to the run's incident, opening one on the first report.

    Independent reporters of one run share the incident but each report is kept.
    """
    run = get_run(tx, who, run_id)
    joined = one(
        tx, "SELECT canonical_id FROM incidents WHERE tenant_id = %s AND run_id = %s "
        "AND canonical_id IS NOT NULL", who.tenant_id, run_id,
    )  # fmt: skip
    if joined is not None:
        incident = one(
            tx, "SELECT incident_id, status FROM incidents WHERE tenant_id = %s "
            "AND incident_id = %s", who.tenant_id, joined["canonical_id"],
        )  # fmt: skip
        assert incident is not None
        return _add_report(tx, who, incident, reason, correction, evidence_ref, personal)
    created = one(
        tx,
        "INSERT INTO incidents (tenant_id, incident_id, run_id, status, severity) "
        "VALUES (%s, %s, %s, 'RECEIVED', %s) "
        "ON CONFLICT (tenant_id, run_id) WHERE canonical_id IS NULL DO NOTHING "
        "RETURNING incident_id",
        who.tenant_id, new_id("inc"), run["run_id"], SEVERITY[reason],
    )  # fmt: skip
    if created is not None:
        emit(tx, who.tenant_id, "incident", created["incident_id"], "incident.received")
        move_incident(tx, who.tenant_id, created["incident_id"], "VALIDATING")
    incident = one(
        tx,
        "SELECT incident_id, status FROM incidents WHERE tenant_id = %s AND run_id = %s "
        "AND canonical_id IS NULL",
        who.tenant_id, run_id,
    )  # fmt: skip
    assert incident is not None
    return _add_report(tx, who, incident, reason, correction, evidence_ref, personal)


def _add_report(
    tx: Tx, who: Principal, incident: Row, reason: str, correction: dict[str, Any] | None,
    evidence_ref: str | None, personal: bool,
) -> dict[str, Any]:  # fmt: skip
    added = tx.execute(
        "INSERT INTO feedback (tenant_id, feedback_id, incident_id, principal_id, reason, "
        "proposed_correction, evidence_ref, personal) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (tenant_id, incident_id, principal_id) DO NOTHING",
        (
            who.tenant_id, new_id("fb"), incident["incident_id"], who.principal_id, reason,
            Jsonb(correction) if correction is not None else None, evidence_ref,
            personal,
        ),
    ).rowcount  # fmt: skip
    return {**incident, "report_added": bool(added)}


def review_truth(
    tx: Tx, who: Principal, incident_id: str, verdict: str, reference: dict[str, Any] | None,
    evidence_ref: str, rationale: str,
) -> dict[str, Any]:  # fmt: skip
    """Record a verdict. Only a confirmation carries a reference, and reporters cannot give it."""
    require_capacity(tx, who)
    incident = one(
        tx,
        "SELECT i.status, r.trace FROM incidents i JOIN runs r USING (tenant_id, run_id) "
        "WHERE i.tenant_id = %s AND i.incident_id = %s FOR UPDATE OF i",
        who.tenant_id, incident_id,
    )  # fmt: skip
    if incident is None:
        raise NotFound("INCIDENT_NOT_FOUND")
    if one(
        tx,
        "SELECT 1 FROM feedback WHERE tenant_id = %s AND incident_id = %s AND principal_id = %s",
        who.tenant_id, incident_id, who.principal_id,
    ):  # fmt: skip
        raise Conflict("REPORTER_CANNOT_ADJUDICATE")
    if (verdict == "CONFIRMED") != (reference is not None):
        raise Invalid("REFERENCE_REQUIRED_ONLY_FOR_CONFIRMED")
    observed = {k: incident["trace"][k] for k in ("parsed", "deadline")}
    if reference is not None and reference == observed:
        raise Invalid("REFERENCE_EQUALS_ANSWER", "the recorded answer already matches")
    move_incident(tx, who.tenant_id, incident_id, verdict)
    review_id = new_id("rev")
    tx.execute(
        "INSERT INTO truth_reviews (tenant_id, review_id, incident_id, principal_id, verdict, "
        "reference, evidence_ref, rationale) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        (
            who.tenant_id, review_id, incident_id, who.principal_id, verdict,
            Jsonb(reference) if reference is not None else None, evidence_ref, rationale,
        ),
    )  # fmt: skip
    if reference is not None:
        tx.execute(
            "UPDATE incidents SET reference = %s WHERE tenant_id = %s AND incident_id = %s",
            (Jsonb(reference), who.tenant_id, incident_id),
        )
    audit(tx, who, "truth.reviewed", incident_id, verdict=verdict, review_id=review_id)
    return {"review_id": review_id, "incident_id": incident_id, "status": verdict}


def list_incidents(
    tx: Tx, tenant: str, *, status: str | None, severity: str | None, task: str | None,
    before: tuple[str, str] | None, limit: int,
) -> list[Row]:  # fmt: skip
    """Keyset page, newest first. ``before`` is the (created_at, incident_id) of the last row."""
    return tx.execute(
        """
        SELECT i.incident_id, i.run_id, i.status, i.severity, i.revision, i.created_at, r.task,
               r.bundle_digest, r.final_answer,
               (SELECT count(*) FROM feedback f WHERE f.tenant_id = i.tenant_id
                AND f.incident_id = i.incident_id) AS reports,
               array_remove(ARRAY[
                 CASE WHEN EXISTS (SELECT 1 FROM feedback f WHERE f.tenant_id = i.tenant_id
                   AND f.incident_id = i.incident_id AND f.evidence_ref IS NOT NULL) THEN 'source' END,
                 CASE WHEN i.reference IS NOT NULL THEN 'correct answer' END,
                 CASE WHEN EXISTS (SELECT 1 FROM diagnoses d WHERE d.tenant_id = i.tenant_id
                   AND d.incident_id = i.incident_id AND d.status IN ('SCORED', 'REVIEWED'))
                   THEN 'diagnosis' END], NULL) AS evidence
        FROM incidents i JOIN runs r USING (tenant_id, run_id)
        WHERE i.tenant_id = %(tenant)s
          AND (%(status)s::text IS NULL OR i.status = %(status)s)
          AND (%(severity)s::text IS NULL OR i.severity = %(severity)s)
          AND (%(task)s::text IS NULL OR r.task = %(task)s)
          AND (%(at)s::timestamptz IS NULL OR (i.created_at, i.incident_id) < (%(at)s, %(id)s))
        ORDER BY i.created_at DESC, i.incident_id DESC LIMIT %(limit)s
        """,
        {"tenant": tenant, "status": status, "severity": severity, "task": task, "limit": limit,
         "at": before[0] if before else None, "id": before[1] if before else None},
    ).fetchall()  # fmt: skip


def count_incidents(tx: Tx, tenant: str) -> dict[str, dict[str, int]]:
    """Incidents of the tenant by status, severity and task, whatever page or filter is shown."""
    rows = tx.execute(
        "SELECT i.status, i.severity, r.task, count(*) AS n "
        "FROM incidents i JOIN runs r USING (tenant_id, run_id) WHERE i.tenant_id = %s "
        "GROUP BY GROUPING SETS ((i.status), (i.severity), (r.task))",
        (tenant,),
    ).fetchall()
    return {
        field: {row[field]: row["n"] for row in rows if row[field] is not None}
        for field in ("status", "severity", "task")
    }
