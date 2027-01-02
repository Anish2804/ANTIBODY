"""Staged rollout and rollback.

All routing state sits in one row per tenant. Every write is a compare-and-set on its generation,
so a controller holding an old generation cannot undo a newer decision.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
import yaml
from psycopg.types.json import Jsonb

from antibody.domain import lifecycle
from antibody.domain.access import Principal
from antibody.domain.conduct import ConductPolicy
from antibody.domain.drift import DriftPolicy
from antibody.domain.gates import GatePolicy
from antibody.domain.manifest import Bundle
from antibody.domain.rollout import StagePolicy, StageWindow, in_canary, judge, last_look, must_halt
from antibody.services import resolution
from antibody.services.errors import Conflict, NotFound, Stale, Unavailable
from antibody.services.intake import load_bundle
from antibody.services.ledger import audit, emit, new_id
from antibody.store.db import Database, Row, Tx, one

NEXT_STAGE = {
    "ELIGIBLE": "SHADOW", "SHADOW": "CANARY_05", "CANARY_05": "CANARY_25",
    "CANARY_25": "ACTIVE_100",
}  # fmt: skip

# Share of users whose questions the previous bundle also answers, unseen, after a full release.
CONTROL_SHARE = 0.05


@dataclass(frozen=True, slots=True)
class ReleasePolicy:
    gate: GatePolicy
    stage: StagePolicy
    drift: DriftPolicy
    conduct: ConductPolicy


def load_policy(path: Path) -> ReleasePolicy:
    raw = yaml.safe_load(path.read_text())
    return ReleasePolicy(
        GatePolicy(raw["version"], **raw["gate"]), StagePolicy(**raw["stage"]),
        DriftPolicy(**raw["drift"]), ConductPolicy(**raw["conduct"]),
    )  # fmt: skip


@dataclass(frozen=True, slots=True)
class Route:
    generation: int
    bundle_digest: str
    cohort: str
    shadow_candidate: str | None
    shadow_digest: str | None
    control: bool = False
    """The shadow is the previous bundle, kept as a control after a full release."""


def initialize(tx: Tx, tenant: str, bundle_digest: str) -> None:
    tx.execute(
        "INSERT INTO deployments (tenant_id, generation, stable_digest, salt) "
        "VALUES (%s, 1, %s, %s)",
        (tenant, bundle_digest, new_id("salt")),
    )
    _record(tx, tenant, 1, None, "BASELINE", "initial deployment")


def deployment(tx: Tx, tenant: str, *, lock: bool = False) -> Row:
    query = "SELECT * FROM deployments WHERE tenant_id = %s"
    row = one(tx, query + " FOR UPDATE", tenant) if lock else one(tx, query, tenant)
    if row is None:
        raise NotFound("DEPLOYMENT_NOT_FOUND")
    return row


def route(tx: Tx, tenant: str, subject: str, *, stable_only: bool = False) -> Route:
    """Choose the bundle that serves a subject, or refuse while a recovery is unverified."""
    row = _routing(tx, tenant)
    if not row["available"]:
        raise Unavailable("RECOVERY_IN_PROGRESS")
    if stable_only:
        return Route(row["generation"], row["stable_digest"], "stable", None, None)
    return _assign(row, subject)


def _routing(tx: Tx, tenant: str) -> Row:
    row = one(
        tx,
        "SELECT d.*, c.bundle_digest AS candidate_digest, a.candidate_id AS released "
        "FROM deployments d LEFT JOIN candidates c USING (tenant_id, candidate_id) "
        "LEFT JOIN candidates a ON a.tenant_id = d.tenant_id AND a.bundle_digest = d.stable_digest "
        "AND a.status = 'ACTIVE_100' WHERE d.tenant_id = %s",
        tenant,
    )
    if row is None:
        raise NotFound("DEPLOYMENT_NOT_FOUND")
    return row


def _assign(row: Row, subject: str) -> Route:
    """Assignment is a pure function of subject, salt and share."""
    if row["candidate_id"] and in_canary(subject, row["salt"], row["share"]):
        return Route(row["generation"], row["candidate_digest"], "candidate", None, None)
    if (
        row["candidate_id"] is None and row["released"] and row["previous_digest"]
        and in_canary(subject, row["salt"], CONTROL_SHARE)
    ):  # fmt: skip
        return Route(row["generation"], row["stable_digest"], "stable", row["released"],
                     row["previous_digest"], control=True)  # fmt: skip
    shadow = (row["candidate_id"], row["candidate_digest"]) if row["shadow"] else (None, None)
    return Route(row["generation"], row["stable_digest"], "stable", *shadow)


def _record(
    tx: Tx, tenant: str, generation: int, candidate: str | None, stage: str, reason: str,
    evidence: Any = None,
) -> None:  # fmt: skip
    tx.execute(
        "INSERT INTO stage_history (tenant_id, generation, candidate_id, stage, reason, "
        "window_evidence) VALUES (%s, %s, %s, %s, %s, %s)",
        (tenant, generation, candidate, stage, reason, Jsonb(evidence)),
    )


def set_candidate_status(tx: Tx, tenant: str, candidate_id: str, target: str) -> Row:
    row = one(
        tx, "SELECT * FROM candidates WHERE tenant_id = %s AND candidate_id = %s FOR UPDATE",
        tenant, candidate_id,
    )  # fmt: skip
    if row is None:
        raise NotFound("CANDIDATE_NOT_FOUND")
    try:
        lifecycle.require("candidate", row["status"], target)
    except lifecycle.TransitionError as error:
        raise Conflict("STAGE_NOT_ALLOWED", str(error)) from None
    tx.execute(
        "UPDATE candidates SET status = %s, revision = revision + 1 "
        "WHERE tenant_id = %s AND candidate_id = %s",
        (target, tenant, candidate_id),
    )
    emit(tx, tenant, "candidate", candidate_id, f"candidate.{target.lower()}", row["revision"] + 1)
    return row


def _p95(values: list[float]) -> float | None:
    return float(np.percentile(values, 95)) if values else None


def stage_window(tx: Tx, tenant: str, current: Row, first: int | None = None) -> StageWindow:
    """Observations since the stage began, or the first of them, against stable traffic."""
    since, candidate = current["stage_started_at"], current["candidate_id"]
    if current["shadow"]:
        rows = tx.execute(
            "SELECT s.trace, r.trace AS stable FROM shadow_results s JOIN runs r "
            "USING (tenant_id, run_id) WHERE s.tenant_id = %s AND s.candidate_id = %s "
            "ORDER BY r.created_at, r.run_id LIMIT %s",
            (tenant, candidate, first),
        ).fetchall()
        traces, stable = [r["trace"] for r in rows], [r["stable"] for r in rows]
    else:
        rows = tx.execute(
            "SELECT trace, cohort FROM runs WHERE tenant_id = %s AND created_at >= %s "
            "AND cohort IN ('stable', 'candidate') ORDER BY created_at, run_id",
            (tenant, since),
        ).fetchall()
        traces = [r["trace"] for r in rows if r["cohort"] == "candidate"][:first]
        stable = [r["trace"] for r in rows if r["cohort"] == "stable"]
    critical = one(
        tx,
        "SELECT count(*) AS n FROM incidents i JOIN runs r USING (tenant_id, run_id) "
        "WHERE i.tenant_id = %s AND r.cohort = 'candidate' AND r.created_at >= %s "
        "AND i.severity = 'critical' AND i.reference IS NOT NULL",
        tenant, since,
    )  # fmt: skip
    assert critical is not None
    errors = [t["error"] for t in traces if t["error"]]
    invalid = sum(e == "UNPARSEABLE_OUTPUT" for e in errors)
    return StageWindow(
        len(traces), len(errors) - invalid, invalid, critical["n"],
        _p95([t["milliseconds"]["generate"] for t in traces]),
        _p95([t["milliseconds"]["generate"] for t in stable]),
    )  # fmt: skip


def assignment(tx: Tx, tenant: str, current: Row) -> list[Row]:
    """How users and kinds of question fell on each side since the stage began."""
    return tx.execute(
        "SELECT r.cohort, count(DISTINCT r.principal_id) AS people, count(*) AS answers, "
        "count(*) FILTER (WHERE r.task = 'policy') AS policy, "
        "count(*) FILTER (WHERE r.task = 'extract') AS extract, "
        "count(*) FILTER (WHERE i.status IN ('RECEIVED', 'VALIDATING', 'DISPUTED')) AS undecided, "
        "count(*) FILTER (WHERE i.reference IS NOT NULL) AS confirmed_errors "
        "FROM runs r LEFT JOIN incidents i ON i.tenant_id = r.tenant_id AND i.run_id = r.run_id "
        "AND i.canonical_id IS NULL WHERE r.tenant_id = %s AND r.created_at >= %s "
        "AND r.cohort IN ('stable', 'candidate') GROUP BY r.cohort ORDER BY r.cohort DESC",
        (tenant, current["stage_started_at"]),
    ).fetchall()


def advance(
    tx: Tx, who: Principal, candidate_id: str, evaluation_id: str, expected_generation: int,
    policy: StagePolicy,
) -> dict[str, Any]:  # fmt: skip
    """Move the candidate exactly one stage, if its evidence window allows it."""
    tenant = who.tenant_id
    current = deployment(tx, tenant, lock=True)
    if current["generation"] != expected_generation:
        raise Stale("DEPLOYMENT_CHANGED", f"generation is {current['generation']}")
    if not current["available"]:
        # A new generation would orphan the open recovery and leave the service closed for good.
        raise Conflict("RECOVERY_IN_PROGRESS")
    candidate = one(
        tx, "SELECT * FROM candidates WHERE tenant_id = %s AND candidate_id = %s",
        tenant, candidate_id,
    )  # fmt: skip
    if candidate is None:
        raise NotFound("CANDIDATE_NOT_FOUND")
    if candidate["evaluation_id"] != evaluation_id:
        raise Stale("EVALUATION_NOT_CURRENT")
    if candidate["status"] not in NEXT_STAGE:
        raise Conflict("STAGE_NOT_ALLOWED", candidate["status"])
    target = NEXT_STAGE[candidate["status"]]
    evidence: dict[str, Any] | None = None
    if target == "SHADOW":
        if current["candidate_id"] is not None:
            raise Conflict("ROLLOUT_IN_PROGRESS", current["candidate_id"])
        if candidate["parent_digest"] != current["stable_digest"]:
            raise Stale("PARENT_NOT_DEPLOYED", "candidate was evaluated against another bundle")
    else:
        if current["candidate_id"] != candidate_id:
            raise Conflict("NOT_THE_ACTIVE_CANDIDATE")
        window = stage_window(tx, tenant, current)
        verdict, reason = judge(window, policy)
        evidence = asdict(window)
        if verdict != "ADVANCE":
            raise Conflict(f"STAGE_{verdict}", reason)
    set_candidate_status(tx, tenant, candidate_id, target)
    generation = expected_generation + 1
    final = target == "ACTIVE_100"
    tx.execute(
        "UPDATE deployments SET generation = %s, candidate_id = %s, share = %s, shadow = %s, "
        "stable_digest = %s, previous_digest = %s, stage_started_at = clock_timestamp() "
        "WHERE tenant_id = %s",
        (
            generation, None if final else candidate_id,
            0.0 if final else lifecycle.STAGE_SHARE[target], target == "SHADOW",
            candidate["bundle_digest"] if final else current["stable_digest"],
            current["stable_digest"] if final else current["previous_digest"], tenant,
        ),
    )  # fmt: skip
    if final:
        # The replaced bundle's candidate, if it came from one, leaves service.
        for old in tx.execute(
            "SELECT candidate_id FROM candidates WHERE tenant_id = %s AND bundle_digest = %s "
            "AND status = 'ACTIVE_100' AND candidate_id <> %s",
            (tenant, current["stable_digest"], candidate_id),
        ).fetchall():
            set_candidate_status(tx, tenant, old["candidate_id"], "RETIRED")
        resolution.confirm_fixes(tx, tenant, candidate_id)
    _record(tx, tenant, generation, candidate_id, target, "advanced", evidence)
    audit(tx, who, "release.advanced", candidate_id, stage=target, generation=generation)
    return {"candidate_id": candidate_id, "stage": target, "generation": generation}


def begin_rollback(tx: Tx, who: Principal, reason: str, expected_generation: int) -> dict[str, Any]:
    """Restore routing atomically. Repeating the command for a generation returns its recovery."""
    tenant = who.tenant_id
    current = deployment(tx, tenant, lock=True)
    earlier = one(
        tx, "SELECT * FROM recoveries WHERE tenant_id = %s AND from_generation = %s",
        tenant, expected_generation,
    )  # fmt: skip
    if earlier is not None:
        return {k: earlier[k] for k in ("recovery_id", "candidate_id", "restored_digest")}
    if current["generation"] != expected_generation:
        raise Stale("DEPLOYMENT_CHANGED", f"generation is {current['generation']}")
    if current["candidate_id"] is not None:
        # Canary: the stable bundle never left service.
        candidate_id, restored = current["candidate_id"], current["stable_digest"]
    else:
        active = one(
            tx,
            "SELECT candidate_id FROM candidates WHERE tenant_id = %s AND bundle_digest = %s "
            "AND status = 'ACTIVE_100'",
            tenant, current["stable_digest"],
        )  # fmt: skip
        if active is None or current["previous_digest"] is None:
            raise Conflict("NOTHING_TO_ROLL_BACK")
        candidate_id, restored = active["candidate_id"], current["previous_digest"]
    status = one(
        tx, "SELECT status FROM candidates WHERE tenant_id = %s AND candidate_id = %s",
        tenant, candidate_id,
    )  # fmt: skip
    assert status is not None
    # A shadow candidate never served anyone, so it is rejected instead of rolled back.
    target = "REJECTED" if status["status"] == "SHADOW" else "ROLLBACK_PENDING"
    set_candidate_status(tx, tenant, candidate_id, target)
    resolution.reopen_fixes(tx, tenant, candidate_id)
    generation = expected_generation + 1
    tx.execute(
        "UPDATE deployments SET generation = %s, stable_digest = %s, previous_digest = NULL, "
        "candidate_id = NULL, share = 0, shadow = false, stage_started_at = clock_timestamp() "
        "WHERE tenant_id = %s",
        (generation, restored, tenant),
    )
    recovery_id = new_id("rec")
    tx.execute(
        "INSERT INTO recoveries (tenant_id, recovery_id, candidate_id, from_generation, "
        "restored_digest, reason, triggered_at, routed_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, now(), clock_timestamp())",
        (tenant, recovery_id, candidate_id, expected_generation, restored, reason),
    )
    _record(tx, tenant, generation, candidate_id, "ROLLBACK", reason)
    audit(tx, who, "release.rolled_back", candidate_id, reason=reason, generation=generation)
    emit(tx, tenant, "deployment", tenant, "deployment.rolled_back", generation, reason=reason)
    return {"recovery_id": recovery_id, "candidate_id": candidate_id, "restored_digest": restored}


Probe = Callable[[Bundle, list[Row]], list[str]]
"""Replay regression cases on a bundle and return the IDs that fail."""


def verify_recovery(db: Database, tenant: str, recovery_id: str, probe: Probe) -> dict[str, Any]:
    """Prove the restored bundle is what routing serves and that it still generates correctly.

    Only cases the restored bundle is known to have passed can fail it: the incident that led to
    the rejected candidate is by definition still broken in the old bundle.
    """
    with db.tx() as tx:
        recovery = one(
            tx, "SELECT * FROM recoveries WHERE tenant_id = %s AND recovery_id = %s",
            tenant, recovery_id,
        )  # fmt: skip
        if recovery is None:
            raise NotFound("RECOVERY_NOT_FOUND")
        if recovery["verified_at"] is not None:
            return dict(recovery["verification"])
        bundle = load_bundle(tx, tenant, recovery["restored_digest"])
        cases = tx.execute(
            "SELECT * FROM regression_cases WHERE tenant_id = %s AND status = 'REQUIRED' "
            "AND known_bad_digest <> %s",
            (tenant, recovery["restored_digest"]),
        ).fetchall()
    started = time.perf_counter()
    try:
        failed = probe(bundle, cases)
        error = None
    except Exception as problem:  # any probe failure must leave service closed, whatever its type
        failed, error = [], f"{type(problem).__name__}: {problem}"
    seconds = round(time.perf_counter() - started, 3)
    with db.tx() as tx:
        current = deployment(tx, tenant, lock=True)
        # Checked on the routing state itself, because a closed service refuses route().
        routing = _routing(tx, tenant)
        served = {_assign(routing, f"probe-{i}").bundle_digest for i in range(50)}
        routed = served == {recovery["restored_digest"]}
        healthy = not failed and error is None and routed
        report = {
            "healthy": healthy, "routing_agrees": routed, "cases": len(cases),
            "failed": failed, "error": error, "probe_seconds": seconds,
        }  # fmt: skip
        candidate = one(
            tx, "SELECT status FROM candidates WHERE tenant_id = %s AND candidate_id = %s",
            tenant, recovery["candidate_id"],
        )  # fmt: skip
        assert candidate is not None
        if candidate["status"] in ("ROLLBACK_PENDING", "RECOVERY_FAILED") and (
            healthy or candidate["status"] == "ROLLBACK_PENDING"
        ):
            target = "ROLLED_BACK" if healthy else "RECOVERY_FAILED"
            set_candidate_status(tx, tenant, recovery["candidate_id"], target)
        tx.execute(
            "UPDATE recoveries SET retry_requested = false WHERE tenant_id = %s "
            "AND recovery_id = %s",
            (tenant, recovery_id),
        )
        if healthy:
            if (
                not current["available"]
                and current["generation"] == recovery["from_generation"] + 1
            ):
                tx.execute(
                    "UPDATE deployments SET available = true WHERE tenant_id = %s", (tenant,)
                )
                emit(tx, tenant, "deployment", tenant, "deployment.reopened", current["generation"])
            tx.execute(
                "UPDATE recoveries SET verified_at = clock_timestamp(), verification = %s "
                "WHERE tenant_id = %s AND recovery_id = %s",
                (Jsonb(report), tenant, recovery_id),
            )
        elif current["generation"] == recovery["from_generation"] + 1:
            # Fail closed: an explicit 503 is safer than an unverified answer.
            tx.execute("UPDATE deployments SET available = false WHERE tenant_id = %s", (tenant,))
            emit(tx, tenant, "deployment", tenant, "deployment.unavailable", current["generation"])
    return report


def retry_recovery(tx: Tx, who: Principal, recovery_id: str) -> dict[str, Any]:
    """Ask the worker to verify again. The service stays closed until a verification succeeds."""
    recovery = one(
        tx, "SELECT * FROM recoveries WHERE tenant_id = %s AND recovery_id = %s FOR UPDATE",
        who.tenant_id, recovery_id,
    )  # fmt: skip
    if recovery is None:
        raise NotFound("RECOVERY_NOT_FOUND")
    if recovery["verified_at"] is not None:
        raise Conflict("RECOVERY_ALREADY_VERIFIED")
    tx.execute(
        "UPDATE recoveries SET retry_requested = true WHERE tenant_id = %s AND recovery_id = %s",
        (who.tenant_id, recovery_id),
    )
    audit(tx, who, "release.recovery_retried", recovery_id)
    return {"recovery_id": recovery_id, "status": "RETRY_REQUESTED"}


def watch(tx: Tx, controller: Principal, policy: StagePolicy) -> dict[str, Any] | None:
    """Automatic halt: roll back the active candidate if its answers violate the policy."""
    current = deployment(tx, controller.tenant_id)
    if current["candidate_id"] is None:
        return None
    whole = stage_window(tx, controller.tenant_id, current)
    look = last_look(whole.events, policy)
    at_look = stage_window(tx, controller.tenant_id, current, look) if look else None
    reason = must_halt(whole, at_look, policy)
    if reason is None:
        return None
    return begin_rollback(tx, controller, f"AUTOMATIC:{reason}", current["generation"])
