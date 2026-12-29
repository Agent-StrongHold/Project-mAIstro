"""Weighted ridge regression for preference heads (ADR-122826-b70a)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

#: Strength of the pull toward zero. With unit-length features one explicit
#: example moves its own prediction halfway to the reward.
DEFAULT_RIDGE = 1.0


@dataclass(frozen=True, slots=True)
class Example:
    """One weighted training example."""

    features: tuple[float, ...]
    reward: float
    weight: float


def predict(theta: Sequence[float], features: Sequence[float]) -> float:
    """Inner product of a head and an example's features."""
    return math.fsum(t * f for t, f in zip(theta, features, strict=False))


def weighted_loss(theta: Sequence[float], examples: Sequence[Example]) -> float:
    """Weighted mean squared error; 0.0 for an empty set."""
    total = sum(e.weight for e in examples)
    if total <= 0.0:
        return 0.0
    return sum(e.weight * (e.reward - predict(theta, e.features)) ** 2 for e in examples) / total


def _accumulate(gram: list[list[float]], target: list[float], e: Example, dim: int) -> None:
    active = [(i, f) for i, f in enumerate(e.features[:dim]) if f != 0.0]
    for pos, (i, fi) in enumerate(active):
        wi = e.weight * fi
        target[i] += wi * e.reward
        row = gram[i]
        for j, fj in active[: pos + 1]:
            row[j] += wi * fj


def _cholesky(gram: list[list[float]]) -> list[list[float]]:
    dim = len(gram)
    low = [[0.0] * dim for _ in range(dim)]
    for i in range(dim):
        for j in range(i + 1):
            acc = gram[i][j] - sum(low[i][k] * low[j][k] for k in range(j))
            low[i][j] = math.sqrt(acc) if i == j else acc / low[j][j]
    return low


def _solve(low: list[list[float]], target: list[float]) -> list[float]:
    dim = len(target)
    mid = [0.0] * dim
    for i in range(dim):
        mid[i] = (target[i] - sum(low[i][k] * mid[k] for k in range(i))) / low[i][i]
    out = [0.0] * dim
    for i in reversed(range(dim)):
        out[i] = (mid[i] - sum(low[k][i] * out[k] for k in range(i + 1, dim))) / low[i][i]
    return out


def fit_ridge(
    examples: Sequence[Example], *, dim: int, ridge: float = DEFAULT_RIDGE
) -> tuple[list[float], list[float]]:
    """Solve ``min Σ w(r - θᵀx)² + ridge‖θ‖²``; return θ and the diagonal precision."""
    gram = [[ridge if i == j else 0.0 for j in range(dim)] for i in range(dim)]
    target = [0.0] * dim
    for example in examples:
        _accumulate(gram, target, example, dim)
    return _solve(_cholesky(gram), target), [gram[i][i] for i in range(dim)]
