"""Watches how people review, report and ask. A finding informs the auditor and blocks nobody."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from psycopg.types.json import Jsonb

from antibody.domain.access import Principal
from antibody.domain.conduct import (
    ConductPolicy,
    Decision,
    heaviest_users,
    unusual_reporters,
    unusual_reviewers,
)
from antibody.services.errors import Throttled
from antibody.services.ledger import emit, new_id
from antibody.store.db import Row, Tx, one

REVIEWS_PER_HOUR = 60


def require_capacity(tx: Tx, who: Principal) -> None:
    """A stolen session must not be able to approve everything that is waiting."""
    # Held to the end of the transaction, so parallel requests are counted one after another.
    tx.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended('review:' || %s || ':' || %s, 0))",
        (who.tenant_id, who.principal_id),
    )
    recent = one(
        tx,
        "SELECT count(*) AS n FROM audit WHERE tenant_id = %s AND principal_id = %s "
        "AND action IN ('patch.reviewed', 'truth.reviewed') "
        "AND occurred_at > now() - interval '1 hour'",
        who.tenant_id, who.principal_id,
    )  # fmt: skip
    if recent is not None and recent["n"] >= REVIEWS_PER_HOUR:
        raise Throttled("TOO_MANY_REVIEWS", f"at most {REVIEWS_PER_HOUR} decisions in an hour")


def check(tx: Tx, tenant: str, policy: ConductPolicy) -> dict[str, Any]:
    reviews = tx.execute(
        "SELECT r.principal_id, p.author, r.decision, "
        "extract(epoch FROM r.created_at - p.created_at)::float8 AS seconds "
        "FROM patch_reviews r JOIN patches p USING (tenant_id, patch_id) "
        "WHERE r.tenant_id = %s AND r.created_at > now() - make_interval(days => %s)",
        (tenant, policy.window_days),
    ).fetchall()
    judged = tx.execute(
        "SELECT f.principal_id, count(*) FILTER (WHERE t.verdict = 'INVALID_FEEDBACK') AS wrong, "
        "count(*) AS reports FROM feedback f JOIN (SELECT DISTINCT ON (incident_id) incident_id, "
        "verdict FROM truth_reviews WHERE tenant_id = %(tenant)s ORDER BY incident_id, "
        "created_at DESC) t USING (incident_id) WHERE f.tenant_id = %(tenant)s "
        "AND f.created_at > now() - make_interval(days => %(days)s) GROUP BY 1",
        {"tenant": tenant, "days": policy.window_days},
    ).fetchall()
    asked = tx.execute(
        "SELECT principal_id, count(*) AS n FROM runs WHERE tenant_id = %s AND cohort <> 'replay' "
        "AND created_at > now() - interval '1 day' GROUP BY 1",
        (tenant,),
    ).fetchall()
    decisions = [
        Decision(r["principal_id"], r["author"], r["decision"] == "APPROVE", r["seconds"])
        for r in reviews
    ]
    found = [
        *unusual_reviewers(decisions, policy),
        *unusual_reporters({r["principal_id"]: (r["wrong"], r["reports"]) for r in judged}, policy),
        *heaviest_users({r["principal_id"]: r["n"] for r in asked}, policy),
    ]
    findings = [asdict(f) for f in found]
    compared = {
        "decisions": len(decisions),
        "reports": sum(r["reports"] for r in judged),
        "questions": sum(r["n"] for r in asked),
    }
    previous = latest(tx, tenant)
    check_id = new_id("cdt")
    tx.execute(
        "INSERT INTO conduct_checks (tenant_id, check_id, compared, findings) "
        "VALUES (%s, %s, %s, %s)",
        (tenant, check_id, Jsonb(compared), Jsonb(findings)),
    )
    # Everyone who reads events sees this one, so it names nobody.
    if _who(findings) != _who(previous["findings"] if previous else []):
        kind = "conduct.detected" if findings else "conduct.cleared"
        emit(tx, tenant, "conduct", check_id, kind, findings=len(findings))
    return {"check_id": check_id, "compared": compared, "findings": findings}


def _who(findings: list[dict[str, Any]]) -> set[tuple[str, str, str | None]]:
    return {(f["person"], f["sign"], f["author"]) for f in findings}


def latest(tx: Tx, tenant: str) -> Row | None:
    return one(
        tx,
        "SELECT check_id, checked_at, compared, findings FROM conduct_checks "
        "WHERE tenant_id = %s ORDER BY checked_at DESC LIMIT 1",
        tenant,
    )


def check_if_due(tx: Tx, tenant: str, policy: ConductPolicy, every_minutes: int = 60) -> bool:
    tx.execute("SELECT pg_advisory_xact_lock(hashtextextended('conduct:' || %s, 0))", (tenant,))
    due = one(
        tx,
        "SELECT NOT EXISTS (SELECT 1 FROM conduct_checks WHERE tenant_id = %s "
        "AND checked_at > now() - make_interval(mins => %s)) AS due",
        tenant, every_minutes,
    )  # fmt: skip
    if due is None or not due["due"]:
        return False
    check(tx, tenant, policy)
    return True
