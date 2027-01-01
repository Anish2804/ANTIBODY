"""Compare two models on held-out cases and decide whether the second may replace the first."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from antibody.evals.scoring import Paired, binomial_upper_bound, mcnemar_exact

BINS = 10
DRAWS = 4000


@dataclass(frozen=True, slots=True)
class Limits:
    """Fixed before a repair is judged. Reports name every limit that differs from the default."""

    min_cases: int = 200
    max_broken: float = 0.02  # one-sided 95% upper bound, among answers that were right
    max_accuracy_loss: float = 0.01  # 95% lower bound of the paired change
    max_label_drop: float = 0.05
    min_label_cases: int = 20
    max_calibration_increase: float = 0.02
    protected_label: str | None = None  # no answer of this label may turn wrong


def mean_interval(values: NDArray[np.float64], seed: int = 727) -> tuple[float, float]:
    """Percentile bootstrap with the browser's generator, so both runtimes give one interval."""
    size = len(values)
    means = np.empty(DRAWS)
    per_chunk = max(1, 2_000_000 // size)
    for start in range(0, DRAWS, per_chunk):
        rows = min(per_chunk, DRAWS - start)
        first = start * size + 1
        counter = np.arange(first, first + rows * size, dtype=np.uint64)
        picks = np.floor(_mulberry32(counter, seed) * size).astype(np.int64)
        means[start : start + rows] = values[picks].reshape(rows, size).sum(1) / size
    means.sort()
    return float(means[int(DRAWS * 0.025)]), float(means[int(np.ceil(DRAWS * 0.975)) - 1])


def _mulberry32(counter: NDArray[np.uint64], seed: int) -> NDArray[np.float64]:
    mask = np.uint64(0xFFFFFFFF)
    state = (np.uint64(seed) + counter * np.uint64(0x6D2B79F5)) & mask
    t = ((state ^ (state >> np.uint64(15))) * (state | np.uint64(1))) & mask
    t ^= (t + (((t ^ (t >> np.uint64(7))) * (t | np.uint64(61))) & mask)) & mask
    return np.asarray((t ^ (t >> np.uint64(14))) / 2**32, dtype=np.float64)


def metrics(p: NDArray[np.float64], truth: NDArray[np.int64], labels: Sequence[str]) -> dict[str, Any]:  # fmt: skip
    answer = p.argmax(1)
    sure = p.max(1)
    right = answer == truth
    each = {}
    for k, label in enumerate(labels):
        found, real = answer == k, truth == k
        hit = int((found & real).sum())
        precision = hit / int(found.sum()) if found.any() else 0.0
        recall = hit / int(real.sum()) if real.any() else 0.0
        both = precision + recall
        each[label] = {
            "cases": int(real.sum()), "precision": precision, "recall": recall,
            "f1": 2 * precision * recall / both if both else 0.0,
        }  # fmt: skip
    present = [m for m in each.values() if m["cases"]]
    place = np.minimum((sure * BINS).astype(np.int64), BINS - 1)
    gap = sum(
        abs(float(right[place == b].sum() - sure[place == b].sum())) for b in range(BINS)
    ) / len(truth)
    chosen = np.maximum(p[np.arange(len(truth)), truth], 1e-300)
    return {
        "cases": len(truth), "accuracy": float(right.mean()),
        **{name: float(np.mean([m[name] for m in present])) for name in ("precision", "recall", "f1")},
        "loss": float(-np.log(chosen).mean()), "calibration_error": gap, "labels": each,
    }  # fmt: skip


def judge(
    before: NDArray[np.float64], after: NDArray[np.float64], truth: NDArray[np.int64],
    labels: Sequence[str], limits: Limits, *, targets_fixed: int, targets: int,
    leaked: int, changed: bool,
) -> dict[str, Any]:  # fmt: skip
    """Rejection has precedence: no gain elsewhere offsets a broken limit."""
    was, now = before.argmax(1) == truth, after.argmax(1) == truth
    paired = Paired.count(was.tolist(), now.tolist())
    low, high = mean_interval(now.astype(np.float64) - was.astype(np.float64))
    old, new = metrics(before, truth, labels), metrics(after, truth, labels)
    broken = binomial_upper_bound(paired.pass_to_fail, int(was.sum()))
    drops = {
        label: old["labels"][label]["recall"] - new["labels"][label]["recall"]
        for label in labels
        if old["labels"][label]["cases"] >= limits.min_label_cases
    }
    worst = max(drops, key=lambda k: drops[k]) if drops else None
    protected = None
    if limits.protected_label is not None:
        own = truth == list(labels).index(limits.protected_label)
        protected = int((own & was & ~now).sum())

    def rule(code: str, value: Any, limit: Any, ok: bool, kind: str = "REJECT") -> dict[str, Any]:
        return {"code": code, "value": value, "limit": limit, "passed": ok, "otherwise": kind}

    rules = [
        rule("MODEL_CHANGED", changed, True, changed),
        rule("NO_TEST_CASE_IN_TRAINING", leaked, 0, leaked == 0),
        rule("TARGETS_FIXED", targets_fixed, targets, targets_fixed == targets),
        rule("BROKEN_ANSWERS", broken, limits.max_broken, broken <= limits.max_broken),
        rule("ACCURACY_CHANGE", low, -limits.max_accuracy_loss, low >= -limits.max_accuracy_loss),
        rule("WORST_LABEL_DROP", drops[worst] if worst else None, limits.max_label_drop,
             worst is None or drops[worst] <= limits.max_label_drop),
        rule("CALIBRATION_CHANGE", new["calibration_error"] - old["calibration_error"],
             limits.max_calibration_increase,
             new["calibration_error"] - old["calibration_error"] <= limits.max_calibration_increase),
        rule("ENOUGH_CASES", len(truth), limits.min_cases, len(truth) >= limits.min_cases, "HOLD"),
    ]  # fmt: skip
    if protected is not None:
        rules.append(rule("PROTECTED_LABEL", protected, 0, protected == 0))
    failed = [r for r in rules if not r["passed"]]
    outcome = "ELIGIBLE" if not failed else (
        "REJECT" if any(r["otherwise"] == "REJECT" for r in failed) else "HOLD"
    )  # fmt: skip
    return {
        "outcome": outcome, "reasons": [r["code"] for r in failed], "rules": rules,
        "worst_label": worst, "before": old, "after": new,
        "fixed": paired.fail_to_pass, "broken": paired.pass_to_fail,
        "still_right": paired.pass_pass, "still_wrong": paired.fail_fail,
        "accuracy_change": [low, high],
        "mcnemar_p": mcnemar_exact(paired.fail_to_pass, paired.pass_to_fail),
    }  # fmt: skip
