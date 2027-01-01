"""Which training records pushed the model towards a wrong answer?

Every method returns one score per training record: higher means more suspected of causing harm.
For ``influence`` and ``checkpoints`` the score is a predicted drop of the loss, in nats, summed over
the queried answers. The others only order the records.

Assumptions and cost, with n records, d features, K labels and Q queries:

influence      The head is at the optimum of a strictly convex objective and one record is a small
               change. Exact Hessian by conjugate gradients: one solve of O(n d K) per iteration.
gradient       Influence with the Hessian replaced by the identity. O(n d).
checkpoints    TracInCP over plain gradient descent from zero (Pruthi et al., 2020). It explains that
               descent, which has not fully converged, not the Newton fit that is served.
neighbours     Cosine similarity to the query, for records that carry another label. No model.
random         A fixed shuffle; the floor every other method has to beat.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np

from antibody.workbench import head
from antibody.workbench.datasets import bucket
from antibody.workbench.features import Matrix

METHODS = ("influence", "gradient", "checkpoints", "neighbours", "random")
DESCENT_STEPS = 200
CHECKPOINTS = 5
SOLVER_TOLERANCE = 1e-8


def _pull(problem: head.Problem, weights: head.Array, along: head.Array) -> head.Array:
    """<along, gradient of each record's loss>, without forming any record's gradient."""
    projected = np.asarray(problem.features @ along)
    return np.asarray((projected * problem.residual(weights)).sum(1))


def query_gradient(features: Matrix, answers: Sequence[int], weights: head.Array) -> head.Array:
    """Gradient of the summed loss of the correct answers."""
    p = head.probabilities(features, weights)
    p[np.arange(len(answers)), list(answers)] -= 1
    return np.asarray(features.T @ p)


def influence_direction(
    problem: head.Problem, weights: head.Array, features: Matrix, answers: Sequence[int]
) -> tuple[head.Array, float]:
    return head.solve(
        problem.curvature(weights), query_gradient(features, answers, weights),
        tolerance=SOLVER_TOLERANCE,
    )  # fmt: skip


def score(
    method: str, problem: head.Problem, weights: head.Array, features: Matrix,
    answers: Sequence[int], record_ids: Sequence[str],
) -> tuple[head.Array, dict[str, Any]]:  # fmt: skip
    if method == "influence":
        direction, residual = influence_direction(problem, weights, features, answers)
        return -_pull(problem, weights, direction), {"solver_residual": residual}
    if method == "gradient":
        return -_pull(problem, weights, query_gradient(features, answers, weights)), {}
    if method == "checkpoints":
        kept, rate = head.descend(problem, DESCENT_STEPS, CHECKPOINTS)
        total = np.zeros(len(record_ids))
        for w in kept:
            total -= rate * _pull(problem, w, query_gradient(features, answers, w))
        return total, {"steps": DESCENT_STEPS, "checkpoints": CHECKPOINTS}
    if method == "neighbours":
        # The bias column adds 1 to every product.
        near = problem.features @ features.T
        near = np.asarray(near.todense() if hasattr(near, "todense") else near) - 1
        other = problem.targets[:, None] != np.array(answers)[None, :]
        return np.asarray((near * other).sum(1)), {}
    if method == "random":
        return np.array([bucket(f"shuffle/{i}", 0) for i in record_ids]), {}
    raise ValueError(f"unknown method {method}")


def order(scores: head.Array) -> list[int]:
    """Best first; equal scores keep dataset order so that every runtime agrees."""
    return [int(i) for i in np.argsort(-scores, kind="stable")]


def leave_out(
    problem: head.Problem, weights: head.Array, features: Matrix, answers: Sequence[int],
    groups: Sequence[Sequence[int]], on_group: Callable[[int, int], None] = lambda _d, _t: None,
) -> list[float]:  # fmt: skip
    """The causal test: retrain without each group and measure how the queried loss changes."""
    before = query_loss(features, answers, weights)
    changes = []
    for done, group in enumerate(groups, 1):
        importance = problem.importance.copy()
        importance[list(group)] = 0
        refit = head.fit(
            head.Problem(problem.features, problem.targets, problem.classes, problem.l2, importance),
            weights,
        )  # fmt: skip
        changes.append(query_loss(features, answers, refit.weights) - before)
        on_group(done, len(groups))
    return changes


def query_loss(features: Matrix, answers: Sequence[int], weights: head.Array) -> float:
    logs = head.log_softmax(np.asarray(features @ weights))
    return float(-logs[np.arange(len(answers)), list(answers)].sum())


def correlation(a: Sequence[float], b: Sequence[float]) -> float | None:
    x, y = np.array(a) - np.mean(a), np.array(b) - np.mean(b)
    scale = float(np.sqrt((x**2).sum() * (y**2).sum()))
    return float((x * y).sum()) / scale if scale > 0 else None


def ranks(values: Sequence[float]) -> list[float]:
    """Average ranks for ties."""
    v = np.array(values)
    return [float((v < x).sum() + ((v == x).sum() + 1) / 2) for x in v]


def agreement(predicted: Sequence[float], actual: Sequence[float]) -> dict[str, float | None]:
    return {
        "pearson": correlation(predicted, actual),
        "spearman": correlation(ranks(predicted), ranks(actual)),
    }


def doubtful_labels(
    problem: head.Problem, record_ids: Sequence[str], folds: int = 5
) -> tuple[head.Array, list[int]]:
    """Out-of-fold probability of each given label, and the label the other folds prefer.

    Low values are candidates for review, not proven errors. This is the self-confidence score of
    Confident Learning (Northcutt et al., 2021); no query is needed.
    """
    fold = np.array([int(bucket(f"fold/{i}", 0) * folds) for i in record_ids])
    given = np.zeros(len(record_ids))
    preferred = np.zeros(len(record_ids), dtype=np.int64)
    start = None
    for k in range(folds):
        held = fold == k
        if not held.any():
            continue
        importance = np.where(held, 0.0, problem.importance)
        fitted = head.fit(
            head.Problem(problem.features, problem.targets, problem.classes, problem.l2, importance),
            start,
        )  # fmt: skip
        start = fitted.weights
        p = head.probabilities(problem.features[held], fitted.weights)
        given[held] = p[np.arange(held.sum()), problem.targets[held]]
        preferred[held] = p.argmax(1)
    return given, [int(k) for k in preferred]
