"""Pareto-front machinery for multi-objective selection (epic #911, slice E).

The scalarized objective (``fitness`` / ``objective.py``) folds quality, cost
and latency into one weighted sum, so a candidate that trades a little quality
for a large cost win can never express itself: the fixed weights decide the
trade-off in advance. This module is the multi-objective *search* half of the
slice: it treats the measured evidence as a three-dimensional objective vector

- **quality** — the gated measured task quality (``FitnessComponents.capability_score``);
- **cost efficiency** — ``1/(1+cost)`` when cost was measured;
- **latency efficiency** — ``1/(1+latency)`` when latency was measured,

all oriented "higher is better", and provides the standard machinery —
non-dominated sorting, crowding distance, hypervolume, and the additive
ε-indicator — for selecting *along the front* instead of along one scalar.

Constraint semantics carry over from #853 unchanged: the correctness hard gate
is a constraint, not a tradeable dimension. A genome that fails the gate is
excluded from front computation by the caller (``EvolutionCycle``), exactly as
the scalarized path zeroes it — no cost/latency excellence can compensate a
correctness failure.

Missing evidence stays pessimistic (#853): ``objective_vector_for`` substitutes
the objective's ``missing_evidence_credit`` (0.0) for a cost/latency
measurement that was never taken, and the hypervolume reference point is the
pessimistic origin — a vector that never measured anything occupies no volume,
so absence of evidence can never out-score its presence under this machinery
either.

Governance boundary: selection is an intra-campaign ordering of candidates.
Nothing here promotes anything — activation still flows exclusively through
``PopulationStore.promote_audited`` (``PromotionContract`` + the archive's
historical-retention gate), and a Pareto win confers no promotion authority.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .objective import MISSING_EVIDENCE_CREDIT
from .types import FitnessComponents

#: Dimensions of a measured objective vector, for report/serialization labels.
OBJECTIVE_DIMENSIONS: tuple[str, ...] = ("quality", "cost_efficiency", "latency_efficiency")


@dataclass(frozen=True)
class ObjectiveVector:
    """One candidate's measured (quality, cost, latency) evidence.

    Higher is better on every dimension; all three are measured quantities or
    the pessimistic missing-evidence credit — never context terms (diversity,
    Elo), which stay out of the multi-objective front by the same role split
    the scalarized objective declares in ``fitness.COMPONENT_ROLES``.
    """

    quality: float
    cost_efficiency: float
    latency_efficiency: float

    def as_tuple(self) -> tuple[float, float, float]:
        return (self.quality, self.cost_efficiency, self.latency_efficiency)


def objective_vector_for(
    components: FitnessComponents,
    missing_evidence_credit: float = MISSING_EVIDENCE_CREDIT,
) -> ObjectiveVector:
    """Build the measured objective vector from one fitness computation.

    Missing cost/latency measurements are scored with the objective's
    pessimistic credit (#853) — an unmeasured efficiency never out-scores a
    measured one, because ``missing_evidence_credit`` (0.0) sits below every
    real measurement (``1/(1+cost)`` > 0 for any finite measured cost).
    """
    return ObjectiveVector(
        quality=components.capability_score,
        cost_efficiency=(
            components.cost_efficiency
            if components.cost_efficiency is not None
            else missing_evidence_credit
        ),
        latency_efficiency=(
            components.latency_efficiency
            if components.latency_efficiency is not None
            else missing_evidence_credit
        ),
    )


def dominates(a: ObjectiveVector, b: ObjectiveVector) -> bool:
    """True when ``a`` is at least as good as ``b`` on every dimension and
    strictly better on at least one (weak Pareto dominance)."""
    a_t, b_t = a.as_tuple(), b.as_tuple()
    return all(x >= y for x, y in zip(a_t, b_t, strict=True)) and any(
        x > y for x, y in zip(a_t, b_t, strict=True)
    )


def _domination_graph(
    vectors: Sequence[ObjectiveVector],
) -> tuple[list[int], list[list[int]]]:
    """Pairwise domination counts and domination lists over the input.

    ``domination_counts[i]`` is how many vectors dominate vector ``i``;
    ``dominated[i]`` lists the indices vector ``i`` dominates. Both are
    symmetric views of the same pairwise comparisons.
    """
    n = len(vectors)
    domination_counts = [0] * n
    dominated: list[list[int]] = [[] for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            vi, vj = vectors[i], vectors[j]
            if dominates(vi, vj):
                dominated[i].append(j)
                domination_counts[j] += 1
            elif dominates(vj, vi):
                dominated[j].append(i)
                domination_counts[i] += 1
    return domination_counts, dominated


def non_dominated_sort(vectors: Sequence[ObjectiveVector]) -> list[list[int]]:
    """Split candidate indices into Pareto fronts (fast non-dominated sort).

    Returns a list of index lists: front 0 holds the non-dominated candidates,
    front 1 the candidates dominated only by front 0, and so on. Deterministic:
    fronts list indices in ascending input order, and equal vectors land on the
    same front (neither dominates the other), so a re-sort of identical input
    yields identical output — selection must not depend on list order.
    """
    domination_counts, dominated = _domination_graph(vectors)
    n = len(vectors)
    fronts: list[list[int]] = [[]]
    for i in range(n):
        if domination_counts[i] == 0:
            fronts[0].append(i)
    current = 0
    while fronts[current]:
        nxt: list[int] = []
        for i in sorted(fronts[current]):
            for j in sorted(dominated[i]):
                domination_counts[j] -= 1
                if domination_counts[j] == 0:
                    nxt.append(j)
        current += 1
        fronts.append(sorted(set(nxt)))
    return fronts[:-1]


def crowding_distance(
    vectors: Sequence[ObjectiveVector], front_indices: Sequence[int]
) -> dict[int, float]:
    """Crowding distance per front member (Deb's NSGA-II density estimator).

    Boundary points on each dimension get +inf so extremes survive selection;
    interior points get the normalized spread of their two neighbors. Returns a
    mapping keyed by input index, covering exactly ``front_indices``.
    Deterministic: ties in a dimension's value are broken by index order, so
    identical input computes identical distances.
    """
    if not front_indices:
        return {}
    result: dict[int, float] = dict.fromkeys(front_indices, 0.0)
    dims = len(OBJECTIVE_DIMENSIONS)
    for dim in range(dims):
        ordered = sorted(front_indices, key=lambda i: (vectors[i].as_tuple()[dim], i))
        values = [vectors[i].as_tuple()[dim] for i in ordered]
        lo, hi = values[0], values[-1]
        spread = hi - lo
        if spread <= 0.0:
            # Degenerate (all equal on this dimension): no distance signal —
            # contributions stay 0 rather than inventing spread from nothing.
            result[ordered[0]] = math.inf
            result[ordered[-1]] = math.inf
            continue
        result[ordered[0]] = math.inf
        result[ordered[-1]] = math.inf
        for k in range(1, len(ordered) - 1):
            idx = ordered[k]
            if math.isinf(result[idx]):
                continue
            prev_v = vectors[ordered[k - 1]].as_tuple()[dim]
            next_v = vectors[ordered[k + 1]].as_tuple()[dim]
            result[idx] += (next_v - prev_v) / spread
    return result


def _prune_dominated(points: Sequence[tuple[float, ...]]) -> list[tuple[float, ...]]:
    """Keep only the non-dominated points of a maximization set (dedup)."""
    unique = sorted(set(points), reverse=True)
    kept: list[tuple[float, ...]] = []
    for p in unique:
        if not any(all(q[d] >= p[d] for d in range(len(p))) for q in kept):
            kept.append(p)
    return kept


def hypervolume_2d(points: Sequence[tuple[float, float]], reference: tuple[float, float]) -> float:
    """Exact 2D hypervolume of maximization points w.r.t. a reference point.

    Points below the reference on any dimension are clipped (they contribute no
    volume — the pessimistic-origin convention above).
    """
    clipped = [(max(px - reference[0], 0.0), max(py - reference[1], 0.0)) for px, py in points]
    front = _prune_dominated([p for p in clipped if p[0] > 0.0 and p[1] > 0.0])
    # Sorted ascending by x, a non-dominated front is descending by y, so the
    # staircase area is Σ (x_i - x_{i-1}) * y_i with x_0 anchored at 0.
    area = 0.0
    prev_x = 0.0
    for px, py in sorted(front):
        area += (px - prev_x) * py
        prev_x = px
    return area


def _clipped_non_dominated(
    points: Sequence[tuple[float, ...]], reference: Sequence[float]
) -> list[tuple[float, ...]]:
    """Clip points to the reference quadrant and keep the non-dominated ones.

    Points below the reference on any dimension contribute no volume (clipped),
    consistent with the pessimistic missing-evidence policy: at the origin
    reference, a never-measured candidate occupies zero hypervolume.
    """
    dims = len(reference)
    clipped: list[tuple[float, ...]] = []
    for p in points:
        c = tuple(max(float(p[d]) - reference[d], 0.0) for d in range(dims))
        if all(v > 0.0 for v in c):
            clipped.append(c)
    return _prune_dominated(clipped)


def _hypervolume_3d(front: Sequence[tuple[float, float, float]]) -> float:
    """Exact 3D hypervolume by z-level sweep: the cross-section of the
    dominated volume at height z is exactly the 2D hypervolume of the (x, y)
    projections of the points whose z ≥ that level, so the total is
    Σ slab_height * area(active). O(k · n log n) over k distinct z-levels —
    exact for the research-scale fronts this package evolves (population cap
    200). All coordinates are maximization-oriented, translated to the origin.
    """
    z_levels = sorted({p[2] for p in front})
    total = 0.0
    prev_z = 0.0
    for z_hi in z_levels:
        active = [(p[0], p[1]) for p in front if p[2] >= z_hi]
        total += (z_hi - prev_z) * hypervolume_2d(active, (0.0, 0.0))
        prev_z = z_hi
    return total


def hypervolume(points: Sequence[tuple[float, ...]], reference: Sequence[float]) -> float:
    """Exact hypervolume of maximization points w.r.t. a reference point.

    Supports 2D and 3D (the quality/cost/latency front's dimensionality); a
    higher-dimensional request raises rather than approximating. The 3D case
    sweeps over distinct z-levels (see ``_hypervolume_3d``).
    """
    dims = len(reference)
    if dims not in (2, 3):
        raise ValueError(f"hypervolume supports 2D and 3D, got {dims}D")
    front = _clipped_non_dominated(points, reference)
    if not front:
        return 0.0
    if dims == 2:
        return hypervolume_2d([(p[0], p[1]) for p in front], (0.0, 0.0))
    return _hypervolume_3d([(p[0], p[1], p[2]) for p in front])


def epsilon_indicator(
    front_a: Sequence[tuple[float, ...]], front_b: Sequence[tuple[float, ...]]
) -> float:
    """Additive ε-indicator I_ε+(A, B): the minimum ε by which A must be
    translated (coordinate-wise) to weakly dominate every point of B.

    ε ≤ 0 means A already weakly dominates B; ε > 0 quantifies how far A falls
    short of B. Two selections are compared symmetrically —
    ε(P, S) and ε(S, P) — because neither sign alone says which set is better.
    Empty A returns +inf (nothing dominates B), empty B returns -inf (A
    dominates the empty set trivially); both are ordering statements, not
    measurements, and the report surfaces them as such.
    """
    if not front_a:
        return math.inf
    if not front_b:
        return -math.inf
    worst_gap = -math.inf
    for b in front_b:
        best_for_b = math.inf
        for a in front_a:
            # (b - a): how far A must be *translated up* to cover b. A that
            # already dominates B yields a non-positive value.
            gap = max(b[d] - a[d] for d in range(len(b)))
            best_for_b = min(best_for_b, gap)
        worst_gap = max(worst_gap, best_for_b)
    return worst_gap


def render_front_table(
    ids: Sequence[str], vectors: Sequence[ObjectiveVector], ranks: Sequence[int]
) -> str:
    """Deterministic text table of front membership — the report's tabular view.

    Rows are sorted by (rank, id) so identical state renders identically; the
    table is the stable artifact an operator diffs between cycles, not a
    pretty print. Latency is a column because a 2D scatter can only show two
    of the three dimensions.
    """
    header = f"{'rank':>4}  {'id':<20} {'quality':>9} {'cost_eff':>9} {'lat_eff':>9}"
    rows = sorted(zip(ids, vectors, ranks, strict=True), key=lambda r: (r[2], r[0]))
    lines = [header, "-" * len(header)]
    for gid, vec, rank in rows:
        lines.append(
            f"{rank:>4}  {gid:<20} {vec.quality:>9.4f} "
            f"{vec.cost_efficiency:>9.4f} {vec.latency_efficiency:>9.4f}"
        )
    return "\n".join(lines)


def render_front_scatter(
    ids: Sequence[str], vectors: Sequence[ObjectiveVector], width: int = 40, height: int = 10
) -> str:
    """ASCII scatter of quality (x) vs cost efficiency (y) for a candidate set.

    Front (non-dominated) points render as ``*``, dominated candidates as
    ``.``; identical coordinates collapse onto one cell and the front marker
    wins, so a front point is never hidden behind a dominated one.
    Deterministic: the grid is derived from fixed [0, 1] bounds — both
    dimensions are normalized efficiencies in [0, 1] by construction — so the
    same vectors always render the same picture.
    """
    if not vectors:
        return "(empty front — no measured candidates)"
    grid = [[" " for _ in range(width)] for _ in range(height)]
    marks: list[tuple[str, int, int]] = []
    dominated = non_dominated_sort(vectors)[0]
    for i, vec in enumerate(vectors):
        mark = "*" if i in dominated else "."
        col = min(width - 1, int(vec.quality * (width - 1)))
        row = min(height - 1, int(vec.cost_efficiency * (height - 1)))
        marks.append((mark, col, row))
    for mark, col, row in sorted(marks, key=lambda m: (m[1], m[2], m[0] != ".")):
        grid[row][col] = mark
    # Render top row first (y axis up); column 0 is already the left edge
    # (quality 0), so x increases rightward without transformation.
    lines = ["".join(grid[row]) for row in range(height - 1, -1, -1)]
    lines.append("(x = quality 0→1, y = cost efficiency 0→1, * = front member)")
    return "\n".join(lines)
