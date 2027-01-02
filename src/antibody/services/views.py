"""Read-only listings for the console. Nothing here changes state."""

from __future__ import annotations

from typing import Any

from antibody.domain.access import Principal
from antibody.store.db import Row, Tx


def own_reports(tx: Tx, who: Principal) -> list[Row]:
    """What became of the caller's own reports, without the investigation behind them."""
    return tx.execute(
        "SELECT f.feedback_id, f.reason, f.created_at, i.status, r.input->>'text' AS question, "
        "r.final_answer FROM feedback f JOIN incidents i USING (tenant_id, incident_id) "
        "JOIN runs r USING (tenant_id, run_id) WHERE f.tenant_id = %s AND f.principal_id = %s "
        "ORDER BY f.created_at DESC LIMIT 100",
        (who.tenant_id, who.principal_id),
    ).fetchall()


def regressions(tx: Tx, who: Principal) -> list[Row]:
    """Every permanent case, the oldest first: each one is a failure that must not return."""
    return tx.execute(
        "SELECT g.case_id, g.task_version, g.incident_id, g.status, g.origin, g.input->>'text' AS question, g.reference, "
        "i.status AS incident_status, i.created_at FROM regression_cases g "
        "JOIN incidents i USING (tenant_id, incident_id) WHERE g.tenant_id = %s "
        "ORDER BY i.created_at, g.case_id, g.task_version LIMIT 500",
        (who.tenant_id,),
    ).fetchall()


def training_runs(tx: Tx, who: Principal) -> list[Row]:
    """Finished and running trainings beside the gate's verdict on what each produced."""
    return tx.execute(
        "SELECT t.train_run_id, t.patch_id, j.status, j.created_at, j.finished_at, "
        "CASE WHEN t.config ? 'continue_from' THEN 'continue' ELSE 'retrain' END AS method, "
        "(SELECT count(*) FROM patch_incidents p WHERE p.tenant_id = t.tenant_id "
        " AND p.patch_id = t.patch_id) AS incidents, "
        "(j.result->>'steps')::int AS steps, (j.result->>'final_loss')::float AS final_loss, "
        "(j.result->>'tokens_read')::float / nullif((j.result->>'seconds')::float, 0) "
        "AS tokens_per_second, (j.result->>'worker_peak_mib')::int AS worker_peak_mib, "
        "e.decision->>'outcome' AS outcome, e.decision->'reasons' AS reasons, "
        "(e.evidence->>'benefit_lower')::float AS benefit_lower, "
        "(e.evidence->>'retention_regression_upper')::float AS breakage_upper, "
        "(e.evidence->>'critical_failures')::int AS critical "
        "FROM train_runs t JOIN jobs j USING (tenant_id, job_id) "
        "LEFT JOIN candidates c ON c.tenant_id = t.tenant_id "
        "AND c.candidate_id = j.result->>'candidate_id' "
        "LEFT JOIN evaluations e ON e.tenant_id = c.tenant_id "
        "AND e.evaluation_id = c.evaluation_id "
        "WHERE t.tenant_id = %s ORDER BY j.created_at DESC LIMIT 50",
        (who.tenant_id,),
    ).fetchall()


def shadow_differences(tx: Tx, who: Principal) -> dict[str, Any]:
    """Questions on which the unseen answer differs: the candidate's in the shadow stage, the
    previous bundle's after a full release."""
    current = tx.execute(
        "SELECT d.candidate_id, a.candidate_id AS released FROM deployments d "
        "LEFT JOIN candidates a ON a.tenant_id = d.tenant_id AND a.bundle_digest = d.stable_digest "
        "AND a.status = 'ACTIVE_100' WHERE d.tenant_id = %s",
        (who.tenant_id,),
    ).fetchone()
    chosen = current or {"candidate_id": None, "released": None}
    scope = (
        who.tenant_id, chosen["candidate_id"] or chosen["released"], chosen["candidate_id"] is None,
    )  # fmt: skip
    counted = tx.execute(
        "SELECT count(*) AS compared, count(*) FILTER (WHERE NOT s.agrees) AS different "
        "FROM shadow_results s WHERE s.tenant_id = %s AND s.candidate_id = %s AND s.control = %s",
        scope,
    ).fetchone()
    assert counted is not None
    cases = tx.execute(
        "SELECT s.run_id, r.input->>'text' AS question, r.final_answer AS served, "
        "s.trace->>'answer' AS candidate, s.trace->>'error' AS candidate_error, r.created_at "
        "FROM shadow_results s JOIN runs r USING (tenant_id, run_id) "
        "WHERE s.tenant_id = %s AND s.candidate_id = %s AND s.control = %s AND NOT s.agrees "
        "ORDER BY r.created_at DESC LIMIT 100",
        scope,
    ).fetchall()
    return {**counted, "control": scope[2], "cases": cases}
