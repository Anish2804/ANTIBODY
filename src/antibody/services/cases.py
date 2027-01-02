"""Everything recorded about one incident, assembled for the console."""

from __future__ import annotations

from typing import Any, LiteralString

from antibody.domain.access import Principal
from antibody.services.errors import NotFound
from antibody.store.db import Row, Tx, one

CONTROL_CHOICES = 8


def get_case(tx: Tx, who: Principal, incident_id: str) -> dict[str, Any]:
    scope = {"tenant": who.tenant_id, "incident": incident_id, "choices": CONTROL_CHOICES}

    def rows(query: LiteralString) -> list[Row]:
        return tx.execute(query, scope).fetchall()

    incident = one(
        tx,
        "SELECT i.incident_id, i.run_id, i.status, i.canonical_id, i.severity, i.reference, i.created_at, i.text_removed_at, r.task, "
        "r.input, r.trace, r.final_answer, r.bundle_digest, b.content->>'corpus_revision' "
        "AS corpus_revision FROM incidents i JOIN runs r USING (tenant_id, run_id) "
        "JOIN bundles b ON b.tenant_id = r.tenant_id AND b.digest = r.bundle_digest "
        "WHERE i.tenant_id = %s AND i.incident_id = %s",
        who.tenant_id, incident_id,
    )  # fmt: skip
    if incident is None:
        raise NotFound("INCIDENT_NOT_FOUND")
    return {
        "incident": incident,
        "reviews": rows(
            "SELECT verdict, evidence_ref, rationale, created_at FROM truth_reviews "
            "WHERE tenant_id = %(tenant)s AND incident_id = %(incident)s ORDER BY created_at"
        ),
        "diagnoses": rows(
            "SELECT d.diagnosis_id, d.job_id, d.causes, d.plan, "
            "d.reproduction->>'verdict' AS verdict, d.reproduction->>'reason' AS reason, "
            "j.status AS job_status, j.error AS job_error, j.attempts, j.progress, j.created_at, j.finished_at "
            "FROM diagnoses d JOIN jobs j USING (tenant_id, job_id) "
            "WHERE d.tenant_id = %(tenant)s AND d.incident_id = %(incident)s ORDER BY j.created_at"
        ),
        "attributions": rows(
            "SELECT a.attribution_id, a.diagnosis_id, a.job_id, a.dataset_revision, "
            "j.status AS job_status, j.error AS job_error, j.attempts, j.progress, j.created_at, j.finished_at, "
            "(SELECT array_agg(o.incident_id ORDER BY o.incident_id) FROM attribution_members n "
            " JOIN diagnoses o USING (tenant_id, diagnosis_id) WHERE n.tenant_id = a.tenant_id "
            " AND n.attribution_id = a.attribution_id) AS incidents "
            "FROM attributions a JOIN jobs j USING (tenant_id, job_id) "
            "JOIN attribution_members m USING (tenant_id, attribution_id) "
            "JOIN diagnoses d ON d.tenant_id = m.tenant_id AND d.diagnosis_id = m.diagnosis_id "
            "WHERE a.tenant_id = %(tenant)s AND d.incident_id = %(incident)s ORDER BY j.created_at"
        ),
        "patches": rows(
            "SELECT patch_id, kind, status, digest, author, changes, result_revision, created_at, "
            "expires_at FROM patches WHERE tenant_id = %(tenant)s AND patch_id IN "
            "(SELECT patch_id FROM patch_incidents WHERE tenant_id = %(tenant)s "
            " AND incident_id = %(incident)s) "
            "ORDER BY created_at"
        ),
        "training": rows(
            "SELECT t.train_run_id, t.patch_id, t.job_id, j.result, "
            "j.status AS job_status, j.error AS job_error, j.attempts, j.progress, j.created_at, j.finished_at "
            "FROM train_runs t JOIN jobs j USING (tenant_id, job_id) "
            "JOIN patch_incidents p USING (tenant_id, patch_id) "
            "WHERE t.tenant_id = %(tenant)s AND p.incident_id = %(incident)s ORDER BY j.created_at"
        ),
        # A candidate comes from a training run, or directly from a configuration patch.
        "candidates": rows(
            "SELECT c.candidate_id, c.kind, c.status, c.evaluation_id, e.decision, "
            "j.status AS job_status, j.error AS job_error FROM candidates c "
            "LEFT JOIN evaluations e USING (tenant_id, evaluation_id) "
            "LEFT JOIN jobs j ON j.tenant_id = e.tenant_id AND j.job_id = e.job_id "
            "WHERE c.tenant_id = %(tenant)s AND c.candidate_id IN ("
            " SELECT p.result_revision FROM patches p WHERE p.tenant_id = %(tenant)s"
            " AND p.incident_id = %(incident)s AND p.kind = 'configuration'"
            " UNION SELECT j2.result->>'candidate_id' FROM train_runs t"
            " JOIN jobs j2 USING (tenant_id, job_id) JOIN patch_incidents p2 USING (tenant_id, patch_id)"
            " WHERE t.tenant_id = %(tenant)s AND p2.incident_id = %(incident)s) "
            "ORDER BY c.created_at"
        ),
        # Other learned failures of the same bundle that no patch covers yet.
        "poolable": rows(
            "SELECT DISTINCT ON (d.incident_id) d.diagnosis_id, d.incident_id, "
            "r.input->>'text' AS question FROM diagnoses d "
            "JOIN incidents i USING (tenant_id, incident_id) JOIN runs r USING (tenant_id, run_id) "
            "WHERE d.tenant_id = %(tenant)s AND d.incident_id <> %(incident)s "
            "AND i.status = 'DIAGNOSED' AND d.reproduction->>'verdict' = 'LEARNED' "
            "AND d.baseline_digest IN (SELECT baseline_digest FROM diagnoses "
            " WHERE tenant_id = %(tenant)s AND incident_id = %(incident)s) "
            "ORDER BY d.incident_id, d.diagnosis_id LIMIT 23"
        ),
        "corpora": [
            r["corpus_revision"]
            for r in rows(
                "SELECT DISTINCT corpus_revision FROM source_documents "
                "WHERE tenant_id = %(tenant)s ORDER BY 1"
            )
        ],
        # Runs of the same bundle that nobody disputed, offered as controls for a diagnosis.
        "control_choices": rows(
            "SELECT r.run_id, r.input->>'text' AS question, r.final_answer FROM runs r "
            "JOIN incidents i ON i.tenant_id = r.tenant_id AND i.incident_id = %(incident)s "
            "JOIN runs own ON own.tenant_id = i.tenant_id AND own.run_id = i.run_id "
            "WHERE r.tenant_id = %(tenant)s AND r.bundle_digest = own.bundle_digest "
            "AND r.task = own.task AND r.state = 'COMPLETED' AND r.final_answer IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM incidents x WHERE x.tenant_id = r.tenant_id "
            " AND x.run_id = r.run_id) AND r.input->>'text' <> own.input->>'text' "
            "ORDER BY r.created_at DESC LIMIT %(choices)s"
        ),
    }
