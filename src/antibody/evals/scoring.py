"""Field-level scoring of raw generations and paired comparison statistics."""

from __future__ import annotations

import json
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

SCHEMAS: dict[str, dict[str, type | tuple[type, ...]]] = {
    "policy": {"doc": str, "value": int, "unit": str, "exception": str},
    "extract": {
        "intent": str, "item": str, "quantity": (int, type(None)), "negated": bool, "clarify": bool,
    },
}  # fmt: skip


def parse_answer(task: str, raw: str) -> dict[str, Any] | None:
    """Strict parse: exactly the task's fields with exact types, or None."""
    try:
        value = json.loads(raw)
    except (json.JSONDecodeError, RecursionError):
        return None
    schema = SCHEMAS[task]
    if not isinstance(value, dict) or value.keys() != schema.keys():
        return None
    for name, kind in schema.items():
        # bool is an int subclass, so 'true' would otherwise pass as a number.
        if not isinstance(value[name], kind) or (kind is int and isinstance(value[name], bool)):
            return None
    return value


@dataclass(frozen=True, slots=True)
class CaseScore:
    valid: bool
    correct: bool
    wrong_fields: tuple[str, ...]


def score(task: str, raw: str, expected: str) -> CaseScore:
    parsed = parse_answer(task, raw)
    if parsed is None:
        return CaseScore(False, False, tuple(SCHEMAS[task]))
    reference = json.loads(expected)
    wrong = tuple(k for k in SCHEMAS[task] if parsed[k] != reference[k])
    return CaseScore(True, not wrong, wrong)


@dataclass(frozen=True, slots=True)
class Paired:
    """Transition counts between two systems on identical cases."""

    pass_pass: int
    fail_to_pass: int
    pass_to_fail: int
    fail_fail: int

    @classmethod
    def count(cls, baseline: Sequence[bool], candidate: Sequence[bool]) -> Paired:
        pairs = list(zip(baseline, candidate, strict=True))
        return cls(
            sum(b and c for b, c in pairs),
            sum(c and not b for b, c in pairs),
            sum(b and not c for b, c in pairs),
            sum(not b and not c for b, c in pairs),
        )

    @property
    def total(self) -> int:
        return self.pass_pass + self.fail_to_pass + self.pass_to_fail + self.fail_fail

    @property
    def fix_rate(self) -> float | None:
        failures = self.fail_to_pass + self.fail_fail
        return self.fail_to_pass / failures if failures else None

    @property
    def regression_rate(self) -> float | None:
        successes = self.pass_pass + self.pass_to_fail
        return self.pass_to_fail / successes if successes else None

    @property
    def net_gain(self) -> float | None:
        return (self.fail_to_pass - self.pass_to_fail) / self.total if self.total else None


def grouped_bootstrap(
    deltas: Sequence[float], groups: Sequence[str], *, seed: int, level: float = 0.95,
    draws: int = 10_000,
) -> tuple[float, float]:  # fmt: skip
    """Percentile interval of the mean delta, resampling whole groups."""
    if not deltas:
        raise ValueError("no observations")
    names = sorted(set(groups))
    index = {name: i for i, name in enumerate(names)}
    sums, sizes = np.zeros(len(names)), np.zeros(len(names))
    for delta, group in zip(deltas, groups, strict=True):
        sums[index[group]] += delta
        sizes[index[group]] += 1
    picks = np.random.default_rng(seed).integers(0, len(names), (draws, len(names)))
    means = sums[picks].sum(1) / sizes[picks].sum(1)
    tail = (1 - level) / 2
    low, high = np.quantile(means, [tail, 1 - tail])
    return float(low), float(high)


def binomial_upper_bound(failures: int, total: int, confidence: float = 0.95) -> float:
    """One-sided exact (Clopper-Pearson) upper bound on a failure probability."""
    if not 0 <= failures <= total:
        raise ValueError("failures must lie between 0 and total")
    if total == 0 or failures == total:
        return 1.0
    low, high = failures / total, 1.0
    for _ in range(60):
        middle = (low + high) / 2
        logs = [
            math.lgamma(total + 1) - math.lgamma(k + 1) - math.lgamma(total - k + 1)
            + k * math.log(middle) + (total - k) * math.log1p(-middle)
            for k in range(failures + 1)
        ]  # fmt: skip
        if math.fsum(map(math.exp, logs)) > 1 - confidence:
            low = middle
        else:
            high = middle
    return high


def mcnemar_exact(fail_to_pass: int, pass_to_fail: int) -> float:
    """Two-sided exact McNemar p-value. Valid only for independent discordant pairs."""
    discordant = fail_to_pass + pass_to_fail
    if discordant == 0:
        return 1.0
    tail = sum(math.comb(discordant, k) for k in range(min(fail_to_pass, pass_to_fail) + 1))
    return min(1.0, 2 * tail / 2**discordant)


def ranking_metrics(ranked_ids: Sequence[str], relevant: set[str], k: int) -> dict[str, float]:
    """Precision, recall and reciprocal rank against every relevant record in the universe."""
    if not relevant:
        raise ValueError("no relevant records; report this query separately")
    hits = sum(r in relevant for r in ranked_ids[:k])
    first = next((i for i, r in enumerate(ranked_ids, 1) if r in relevant), None)
    return {
        "precision": hits / k,
        "recall": hits / len(relevant),
        "reciprocal_rank": 1 / first if first else 0.0,
    }
