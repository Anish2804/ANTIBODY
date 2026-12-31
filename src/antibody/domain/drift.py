"""Shift detection between two traffic windows.

A window is a table of users by category. Whole users are permuted between windows, so one user
sending many similar requests is not mistaken for a change in the population.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np

Verdict = Literal["STABLE", "SHIFTED", "INSUFFICIENT"]


@dataclass(frozen=True, slots=True)
class DriftPolicy:
    window_hours: int
    reference_hours: int
    min_subjects: int
    min_distance: float
    alpha: float
    permutations: int


@dataclass(frozen=True, slots=True)
class Shift:
    verdict: Verdict
    distance: float | None
    p_value: float | None
    reference_subjects: int
    recent_subjects: int


def _table(rows: Sequence[tuple[str, str]], categories: Sequence[str]) -> np.ndarray:
    column = {name: i for i, name in enumerate(categories)}
    subjects = {s: i for i, s in enumerate(dict.fromkeys(s for s, _ in rows))}
    table = np.zeros((len(subjects), len(categories)))
    for subject, category in rows:
        table[subjects[subject], column[category]] += 1
    return table


def _distance(first: np.ndarray, second: np.ndarray) -> np.ndarray:
    """Total variation: the largest difference in probability the windows give any event."""
    p = first / first.sum(axis=-1, keepdims=True)
    q = second / second.sum(axis=-1, keepdims=True)
    return np.asarray(np.abs(p - q).sum(axis=-1) / 2)


def compare(
    reference: Sequence[tuple[str, str]], recent: Sequence[tuple[str, str]], policy: DriftPolicy,
    tests: int = 1, seed: int = 0,
) -> Shift:  # fmt: skip
    """``rows`` are (user, category) pairs. ``tests`` is the number of features compared at once."""
    categories = sorted({c for _, c in (*reference, *recent)})
    old, new = _table(reference, categories), _table(recent, categories)
    sizes = len(old), len(new)
    if min(sizes) < policy.min_subjects:
        return Shift("INSUFFICIENT", None, None, *sizes)
    observed = float(_distance(old.sum(axis=0), new.sum(axis=0)))
    pooled = np.concatenate([old, new])
    generator = np.random.default_rng(seed)
    membership = np.zeros((policy.permutations, len(pooled)))
    membership[:, : sizes[0]] = 1
    membership = generator.permuted(membership, axis=1)
    first = membership @ pooled
    null = _distance(first, pooled.sum(axis=0) - first)
    # The observed split is itself one permutation, which keeps the test valid.
    p = float((1 + np.count_nonzero(null >= observed - 1e-12)) / (1 + policy.permutations))
    shifted = observed >= policy.min_distance and p <= policy.alpha / tests
    return Shift("SHIFTED" if shifted else "STABLE", observed, p, *sizes)
