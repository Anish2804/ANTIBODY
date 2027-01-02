"""Cohort assignment and canary health decisions."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Literal


def cohort_position(subject: str, salt: str) -> float:
    """Map a subject to [0, 1). Fixed per salt, so raising the share only ever adds subjects."""
    digest = hashlib.sha256(f"{salt}\x00{subject}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def in_canary(subject: str, salt: str, share: float) -> bool:
    return cohort_position(subject, salt) < share


@dataclass(frozen=True, slots=True)
class StagePolicy:
    min_events: int
    max_error_rate: float
    max_invalid_rate: float
    max_p95_ratio: float
    burst_chance: float = 0.001


@dataclass(frozen=True, slots=True)
class StageWindow:
    """Candidate and stable observations over one evidence window."""

    events: int
    errors: int
    invalid: int
    critical: int
    p95_ms: float | None
    stable_p95_ms: float | None


def judge(
    window: StageWindow, policy: StagePolicy
) -> tuple[Literal["ADVANCE", "HOLD", "HALT"], str]:
    """Critical violations halt at any sample size; every other verdict needs a full window."""
    if window.critical:
        return "HALT", "CRITICAL_VIOLATION"
    if window.events < policy.min_events:
        return "HOLD", "INSUFFICIENT_EVENTS"
    if window.errors / window.events > policy.max_error_rate:
        return "HALT", "ERROR_RATE"
    if window.invalid / window.events > policy.max_invalid_rate:
        return "HALT", "INVALID_OUTPUT_RATE"
    if window.p95_ms is None or not window.stable_p95_ms:
        return "HOLD", "LATENCY_EVIDENCE_MISSING"
    if window.p95_ms > policy.max_p95_ratio * window.stable_p95_ms:
        return "HALT", "LATENCY_REGRESSION"
    return "ADVANCE", "WITHIN_LIMITS"


def last_look(events: int, policy: StagePolicy) -> int:
    """The newest review point: the minimum, then every doubling. 0 before the first.

    A limit tested after every answer is crossed by chance sooner or later. Testing it only at
    these points keeps the number of chances small and independent of how often the worker looks.
    """
    look = policy.min_events
    while 2 * look <= events:
        look *= 2
    return look if events >= policy.min_events else 0


def chance(failures: int, events: int, rate: float) -> float:
    """Probability of at least ``failures`` in ``events`` if each fails with ``rate``."""
    fewer = (math.comb(events, k) * rate**k * (1 - rate) ** (events - k) for k in range(failures))
    return max(0.0, 1.0 - math.fsum(fewer))


def must_halt(whole: StageWindow, at_look: StageWindow | None, policy: StagePolicy) -> str | None:
    """Reason to halt a running stage, or None. ``at_look`` holds the answers up to the last look."""
    if whole.critical:
        return "CRITICAL_VIOLATION"
    for reason, failures, allowed in (
        ("ERROR_RATE", whole.errors, policy.max_error_rate),
        ("INVALID_OUTPUT_RATE", whole.invalid, policy.max_invalid_rate),
    ):
        if failures and chance(failures, whole.events, allowed) <= policy.burst_chance:
            return reason
    if at_look is None:
        return None
    verdict, reason = judge(at_look, policy)
    return reason if verdict == "HALT" else None
