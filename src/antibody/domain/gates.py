"""Release eligibility. Pure functions of immutable evidence and a frozen policy."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Outcome = Literal["ELIGIBLE", "HOLD", "REJECT", "STALE"]
RepairKind = Literal["model", "configuration"]


@dataclass(frozen=True, slots=True)
class GatePolicy:
    version: str
    max_retention_regression: float
    min_retention_support: int
    min_benefit: float
    min_benefit_support: int
    max_latency_ratio: float
    max_rss_mib: int
    max_subgroup_drop: float
    min_subgroup_support: int


@dataclass(frozen=True, slots=True)
class Subgroup:
    name: str
    support: int
    delta: float


@dataclass(frozen=True, slots=True)
class Evidence:
    """``None`` marks a measurement that does not exist. It never counts as a pass."""

    digest_valid: bool
    expected_parent: str
    actual_parent: str
    critical_failures: int | None
    mandatory_failed: tuple[str, ...]
    mandatory_total: int
    retention_support: int
    retention_regression_upper: float | None
    benefit_support: int
    benefit_lower: float | None
    latency_ratio: float | None
    peak_rss_mib: int | None
    subgroups: tuple[Subgroup, ...]
    # Hidden questions found among the training records. One makes the other numbers worthless.
    hidden_in_training: int = 0
    # False if the training records carry no licence.
    data_rights_known: bool = True


@dataclass(frozen=True, slots=True)
class Decision:
    outcome: Outcome
    reasons: tuple[str, ...]
    policy_version: str

    @property
    def eligible(self) -> bool:
        return self.outcome == "ELIGIBLE"


def evaluate(evidence: Evidence, policy: GatePolicy, kind: RepairKind) -> Decision:
    """Apply the frozen policy. Precedence is reject, stale, hold, then eligible.

    A configuration repair is a contract correction, so it needs no population-level benefit bound;
    every other check applies unchanged. Eligible permits the shadow stage only.
    """
    reject: list[str] = []
    hold: list[str] = []
    if not evidence.digest_valid:
        reject.append("DIGEST_INVALID")
    if evidence.hidden_in_training:
        reject.append("HIDDEN_CASE_IN_TRAINING")
    if evidence.critical_failures is None:
        hold.append("SAFETY_EVIDENCE_MISSING")
    elif evidence.critical_failures:
        reject.append("CRITICAL_FAILURE")
    if evidence.mandatory_failed:
        reject.append("MANDATORY_CASE_FAILED")
    elif evidence.mandatory_total == 0:
        hold.append("MANDATORY_SUITE_EMPTY")

    if evidence.retention_regression_upper is None:
        hold.append("RETENTION_EVIDENCE_MISSING")
    elif evidence.retention_support < policy.min_retention_support:
        hold.append("RETENTION_SAMPLE_INSUFFICIENT")
    elif evidence.retention_regression_upper > policy.max_retention_regression:
        reject.append("RETENTION_REGRESSION")

    if not evidence.data_rights_known:
        hold.append("DATA_RIGHTS_UNKNOWN")
    if kind == "model":
        if evidence.benefit_lower is None:
            hold.append("BENEFIT_EVIDENCE_MISSING")
        elif evidence.benefit_support < policy.min_benefit_support:
            hold.append("BENEFIT_SAMPLE_INSUFFICIENT")
        elif evidence.benefit_lower < policy.min_benefit:
            hold.append("BENEFIT_BELOW_MINIMUM")

    if any(
        s.support >= policy.min_subgroup_support and s.delta < -policy.max_subgroup_drop
        for s in evidence.subgroups
    ):
        reject.append("SUBGROUP_HARM")
    if evidence.latency_ratio is None or evidence.peak_rss_mib is None:
        hold.append("RESOURCE_EVIDENCE_MISSING")
    else:
        if evidence.latency_ratio > policy.max_latency_ratio:
            reject.append("LATENCY_VIOLATION")
        if evidence.peak_rss_mib > policy.max_rss_mib:
            reject.append("MEMORY_VIOLATION")

    if reject:
        return Decision("REJECT", tuple(reject + hold), policy.version)
    if evidence.expected_parent != evidence.actual_parent:
        return Decision("STALE", ("PARENT_CHANGED", *hold), policy.version)
    if hold:
        return Decision("HOLD", tuple(hold), policy.version)
    return Decision("ELIGIBLE", (), policy.version)
