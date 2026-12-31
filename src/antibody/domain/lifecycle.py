"""Entity lifecycles as data. A transition absent from these tables is refused."""

from __future__ import annotations

from collections.abc import Mapping


class TransitionError(ValueError):
    pass


INCIDENT: Mapping[str, frozenset[str]] = {
    "RECEIVED": frozenset({"VALIDATING", "DUPLICATE"}),
    "VALIDATING": frozenset({"CONFIRMED", "DISPUTED", "INVALID_FEEDBACK", "DUPLICATE"}),
    "DISPUTED": frozenset({"CONFIRMED", "INVALID_FEEDBACK"}),
    "CONFIRMED": frozenset({"REPRODUCED", "NOT_REPRODUCED", "INCONCLUSIVE"}),
    "REPRODUCED": frozenset({"DIAGNOSED", "INCONCLUSIVE"}),
    "NOT_REPRODUCED": frozenset({"CONFIRMED", "CLOSED"}),
    "INCONCLUSIVE": frozenset({"CONFIRMED", "CLOSED"}),
    "DIAGNOSED": frozenset({"REPAIR_PENDING", "INCONCLUSIVE"}),
    "REPAIR_PENDING": frozenset({"VERIFIED_FIXED", "DIAGNOSED"}),
    "VERIFIED_FIXED": frozenset({"CLOSED", "CONFIRMED"}),
    # A recurrence reopens the case at the last point that still holds.
    "CLOSED": frozenset({"CONFIRMED"}),
    "INVALID_FEEDBACK": frozenset(),
    "DUPLICATE": frozenset(),
}

DIAGNOSIS: Mapping[str, frozenset[str]] = {
    "PLANNED": frozenset({"RUNNING"}),
    "RUNNING": frozenset({"SCORED", "FAILED"}),
    "SCORED": frozenset({"REVIEWED"}),
    "REVIEWED": frozenset(),
    "FAILED": frozenset(),
}

PATCH: Mapping[str, frozenset[str]] = {
    "DRAFT": frozenset({"SUBMITTED", "SUPERSEDED"}),
    "SUBMITTED": frozenset({"APPROVED", "REJECTED", "STALE", "SUPERSEDED", "EXPIRED"}),
    "APPROVED": frozenset({"APPLIED", "STALE", "EXPIRED"}),
    "APPLIED": frozenset(),
    "REJECTED": frozenset(),
    "SUPERSEDED": frozenset(),
    "EXPIRED": frozenset(),
    "STALE": frozenset(),
}

JOB: Mapping[str, frozenset[str]] = {
    "QUEUED": frozenset({"LEASED", "CANCELLED"}),
    "LEASED": frozenset({"RUNNING", "FAILED_RETRYABLE", "FAILED_FINAL", "CANCEL_REQUESTED"}),
    "RUNNING": frozenset(
        {"CHECKPOINTED", "SUCCEEDED", "FAILED_RETRYABLE", "FAILED_FINAL", "CANCEL_REQUESTED"}
    ),
    "CHECKPOINTED": frozenset(
        {"CHECKPOINTED", "SUCCEEDED", "FAILED_RETRYABLE", "FAILED_FINAL", "CANCEL_REQUESTED"}
    ),
    "FAILED_RETRYABLE": frozenset({"LEASED", "QUARANTINED", "CANCELLED"}),
    "CANCEL_REQUESTED": frozenset({"CANCELLED", "FAILED_FINAL"}),
    "SUCCEEDED": frozenset(),
    "FAILED_FINAL": frozenset(),
    "CANCELLED": frozenset(),
    "QUARANTINED": frozenset(),
}

CANDIDATE: Mapping[str, frozenset[str]] = {
    "BUILT": frozenset({"EVALUATING"}),
    "EVALUATING": frozenset({"ELIGIBLE", "REJECTED", "HELD"}),
    "HELD": frozenset({"EVALUATING", "REJECTED"}),
    "ELIGIBLE": frozenset({"SHADOW", "REJECTED"}),
    "SHADOW": frozenset({"CANARY_05", "REJECTED", "HELD"}),
    "CANARY_05": frozenset({"CANARY_25", "ROLLBACK_PENDING"}),
    "CANARY_25": frozenset({"ACTIVE_100", "ROLLBACK_PENDING"}),
    "ACTIVE_100": frozenset({"ROLLBACK_PENDING", "RETIRED"}),
    "ROLLBACK_PENDING": frozenset({"ROLLED_BACK", "RECOVERY_FAILED"}),
    "RECOVERY_FAILED": frozenset({"ROLLED_BACK"}),
    "ROLLED_BACK": frozenset(),
    "REJECTED": frozenset(),
    "RETIRED": frozenset(),
}

REGRESSION: Mapping[str, frozenset[str]] = {
    "DRAFT": frozenset({"VERIFIED"}),
    "VERIFIED": frozenset({"REQUIRED"}),
    # Superseding needs a newer task version; see RegressionCase in the service layer.
    "REQUIRED": frozenset({"SUPERSEDED"}),
    "SUPERSEDED": frozenset(),
}

LIFECYCLES: Mapping[str, Mapping[str, frozenset[str]]] = {
    "incident": INCIDENT,
    "diagnosis": DIAGNOSIS,
    "patch": PATCH,
    "job": JOB,
    "candidate": CANDIDATE,
    "regression": REGRESSION,
}

STAGE_SHARE: Mapping[str, float] = {
    "SHADOW": 0.0,
    "CANARY_05": 0.05,
    "CANARY_25": 0.25,
    "ACTIVE_100": 1.0,
}


def require(kind: str, current: str, target: str) -> None:
    """Raise unless ``current -> target`` is a declared transition of ``kind``."""
    table = LIFECYCLES[kind]
    if current not in table or target not in table:
        raise TransitionError(f"unknown {kind} state in {current} -> {target}")
    if target not in table[current]:
        raise TransitionError(f"{kind} cannot move from {current} to {target}")
