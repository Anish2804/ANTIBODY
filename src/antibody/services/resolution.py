"""How a case ends: fixed by a release, closed by a person, or joined to an earlier case."""

from __future__ import annotations

from typing import Any

from antibody.domain.access import Principal
from antibody.services.conduct import require_capacity
from antibody.services.errors import Conflict, Invalid, NotFound
from antibody.services.ledger import audit, move_incident
from antibody.store.db import Row, Tx, one


def _repaired_by(tx: Tx, tenant: str, candidate_id: str, statuses: list[str]) -> list[str]:
    """Incidents whose patch led to the candidate, directly or through a training run."""
    rows = tx.execute(
        "SELECT DISTINCT i.incident_id FROM incidents i "
        "JOIN patch_incidents m USING (tenant_id, incident_id) "
        "JOIN patches p USING (tenant_id, patch_id) "
        "LEFT JOIN train_runs t USING (tenant_id, patch_id) "
        "LEFT JOIN jobs j ON j.tenant_id = t.tenant_id AND j.job_id = t.job_id "
        "WHERE i.tenant_id = %s AND i.status = ANY(%s) "
        "AND (p.result_revision = %s OR j.result->>'candidate_id' = %s) ORDER BY 1",
        (tenant, statuses, candidate_id, candidate_id),
    ).fetchall()
    return [r["incident_id"] for r in rows]


def confirm_fixes(tx: Tx, tenant: str, candidate_id: str) -> None:
    """The gate passed every permanent case, so the released candidate answers these correctly."""
    for incident in _repaired_by(tx, tenant, candidate_id, ["REPAIR_PENDING"]):
        move_incident(tx, tenant, incident, "VERIFIED_FIXED")


def reopen_fixes(tx: Tx, tenant: str, candidate_id: str) -> None:
    """The restored version gives the wrong answer again."""
    for incident in _repaired_by(tx, tenant, candidate_id, ["VERIFIED_FIXED", "CLOSED"]):
        move_incident(tx, tenant, incident, "CONFIRMED")


def _locked(tx: Tx, tenant: str, incident_id: str) -> Row:
    row = one(
        tx, "SELECT * FROM incidents WHERE tenant_id = %s AND incident_id = %s FOR UPDATE",
        tenant, incident_id,
    )  # fmt: skip
    if row is None:
        raise NotFound("INCIDENT_NOT_FOUND")
    return row


def close(tx: Tx, who: Principal, incident_id: str, rationale: str) -> dict[str, Any]:
    """A later CONFIRMED verdict, or a rollback of the repair, opens the case again."""
    require_capacity(tx, who)
    _locked(tx, who.tenant_id, incident_id)
    move_incident(tx, who.tenant_id, incident_id, "CLOSED")
    audit(tx, who, "incident.closed", incident_id, rationale=rationale)
    return {"incident_id": incident_id, "status": "CLOSED"}


def join(tx: Tx, who: Principal, incident_id: str, canonical_id: str) -> dict[str, Any]:
    """Mark a case as a duplicate. Later reports of its answer go to the canonical case."""
    require_capacity(tx, who)
    if incident_id == canonical_id:
        raise Invalid("DUPLICATE_OF_ITSELF")
    # Locked in one order, so two people joining the same pair cannot block each other.
    rows = {i: _locked(tx, who.tenant_id, i) for i in sorted((incident_id, canonical_id))}
    if rows[canonical_id]["canonical_id"] is not None:
        raise Conflict("CANONICAL_IS_A_DUPLICATE", rows[canonical_id]["canonical_id"])
    if one(
        tx, "SELECT 1 FROM incidents WHERE tenant_id = %s AND canonical_id = %s",
        who.tenant_id, incident_id,
    ):  # fmt: skip
        raise Conflict("HAS_DUPLICATES", "join those cases to the other one first")
    move_incident(tx, who.tenant_id, incident_id, "DUPLICATE")
    tx.execute(
        "UPDATE incidents SET canonical_id = %s WHERE tenant_id = %s AND incident_id = %s",
        (canonical_id, who.tenant_id, incident_id),
    )
    audit(tx, who, "incident.joined", incident_id, canonical=canonical_id)
    return {"incident_id": incident_id, "status": "DUPLICATE", "canonical_id": canonical_id}
