"""The trained part of the classifier: L2-regularized softmax regression.

    J(W) = sum_i s_i * nll_i(W) + l2/2 * ||W||^2

The sum is not divided by the number of records, so removing record i is exactly s_i -> 0. J is
strictly convex: the optimum is unique, and influence functions, which assume one, apply to it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import sparse

from antibody.workbench.features import Matrix

Array = NDArray[np.float64]
GRADIENT_TOLERANCE = 1e-6
MAX_NEWTON_STEPS = 50


def with_bias(features: Matrix) -> Matrix:
    ones = np.ones((features.shape[0], 1))
    if sparse.issparse(features):
        return sparse.csr_matrix(sparse.hstack([features, ones]))
    return np.hstack([features, ones])


def log_softmax(logits: Array) -> Array:
    shifted = logits - logits.max(1, keepdims=True)
    return np.asarray(shifted - np.log(np.exp(shifted).sum(1, keepdims=True)))


def probabilities(features: Matrix, weights: Array) -> Array:
    return np.exp(log_softmax(np.asarray(features @ weights)))


@dataclass(frozen=True, slots=True)
class Problem:
    """Training data of one fit. ``features`` already carry the bias column."""

    features: Matrix
    targets: NDArray[np.int64]
    classes: int
    l2: float
    importance: Array

    def residual(self, weights: Array) -> Array:
        """dJ/dlogits without regularization: s_i * (p_i - y_i)."""
        p = probabilities(self.features, weights)
        p[np.arange(len(self.targets)), self.targets] -= 1
        return p * self.importance[:, None]

    def objective(self, weights: Array) -> float:
        logs = log_softmax(np.asarray(self.features @ weights))
        nll = -logs[np.arange(len(self.targets)), self.targets]
        return float(self.importance @ nll + self.l2 / 2 * (weights**2).sum())

    def gradient(self, weights: Array) -> Array:
        return np.asarray(self.features.T @ self.residual(weights)) + self.l2 * weights

    def curvature(self, weights: Array) -> Callable[[Array], Array]:
        """Product with the exact Hessian, which is never formed: it has (d*K)^2 entries."""
        p = probabilities(self.features, weights)

        def product(direction: Array) -> Array:
            along = np.asarray(self.features @ direction)
            inner = p * (along - (p * along).sum(1, keepdims=True)) * self.importance[:, None]
            return np.asarray(self.features.T @ inner) + self.l2 * direction

        return product


def solve(product: Callable[[Array], Array], right: Array, *, tolerance: float, limit: int = 500
          ) -> tuple[Array, float]:  # fmt: skip
    """Conjugate gradients. Returns the solution and its relative residual."""
    x = np.zeros_like(right)
    r, p = right.copy(), right.copy()
    norm = float((right**2).sum())
    if norm == 0:
        return x, 0.0
    rr = norm
    for _ in range(limit):
        if rr <= tolerance**2 * norm:
            break
        ap = product(p)
        step = rr / float((p * ap).sum())
        x += step * p
        r -= step * ap
        new = float((r**2).sum())
        p = r + new / rr * p
        rr = new
    return x, float(np.sqrt(rr / norm))


@dataclass(frozen=True, slots=True)
class Fit:
    weights: Array
    objective: float
    gradient_norm: float
    steps: int


def fit(problem: Problem, start: Array | None = None,
        on_step: Callable[[int, float], None] = lambda _step, _norm: None) -> Fit:  # fmt: skip
    """Newton's method with inexact solves and a backtracking line search."""
    shape = (problem.features.shape[1], problem.classes)
    weights = np.zeros(shape) if start is None else start.copy()
    value = problem.objective(weights)
    scale = max(1.0, float(problem.importance.sum()))
    # Near the optimum the decrease drops below what a sum of this size can resolve.
    rounding = 1e-13 * max(1.0, abs(value))
    for step in range(MAX_NEWTON_STEPS + 1):
        gradient = problem.gradient(weights)
        norm = float(np.sqrt((gradient**2).sum()))
        on_step(step, norm)
        if norm <= GRADIENT_TOLERANCE:
            return Fit(weights, value, norm, step)
        # Solving loosely while far from the optimum keeps fast convergence at a fraction of the cost.
        direction, _ = solve(
            problem.curvature(weights), -gradient, tolerance=min(0.1, (norm / scale) ** 0.5)
        )
        slope = float((direction * gradient).sum())
        size = 1.0
        while (
            new := problem.objective(weights + size * direction)
        ) > value + 1e-4 * size * slope + rounding:
            size /= 2
            if size < 1e-10:
                return Fit(weights, value, norm, step)
        weights, value = weights + size * direction, new
    raise FloatingPointError("the classifier did not converge")


def descend(problem: Problem, steps: int, keep: int) -> tuple[list[Array], float]:
    """Plain gradient descent from zero, for the checkpoint method. Returns ``keep`` checkpoints.

    The rate is 1/L for the curvature bound L = l2 + n: the softmax contributes at most 1/2, and a
    unit-length vector with its bias has squared length 2.
    """
    weights = np.zeros((problem.features.shape[1], problem.classes))
    rate = 1 / (problem.l2 + float(problem.importance.sum()))
    marks = {round(steps * (i + 0.5) / keep) for i in range(keep)}
    kept = []
    for step in range(steps):
        if step in marks:
            kept.append(weights.copy())
        weights -= rate * problem.gradient(weights)
    return kept, rate * steps / len(kept)


def describe(fitted: Fit) -> dict[str, Any]:
    return {
        "objective": fitted.objective, "gradient_norm": fitted.gradient_norm,
        "steps": fitted.steps, "parameters": int(fitted.weights.size),
    }  # fmt: skip
