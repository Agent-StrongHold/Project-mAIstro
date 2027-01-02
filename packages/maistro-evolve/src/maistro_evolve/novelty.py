"""Novelty search and quality-diversity (MAP-Elites) selection (epic #911, slice E).

Scalarized and Pareto selection both rank candidates purely on measured
objective evidence, so the population converges onto whichever basin of
attraction the benchmarks reward first — the local-optimum trap the slice
targets. The two classic escapes, integrated here on the same selection seam
as the Pareto machinery:

- **Novelty search** scores each candidate by how far its *behavior* sits from
  recorded behavior (mean distance to the k nearest neighbors in behavior
  space), so genuinely different architectures earn selection pressure even
  while their measured scores are mediocre. Behavior is the genome's
  structural trait vector (``diversity.trait_vector``) — architecture, not
  scores — so novelty measures *what the candidate is*, never *what it
  claims*.

- **Quality-diversity (MAP-Elites)** discretizes behavior space into an
  n-dimensional grid and keeps, per cell, only the highest-*measured*-quality
  candidate ever observed there. The elite set is the search's diverse memory:
  breeding from it covers behavior space instead of a single peak.

Pessimistic-evidence rule (#853, carried into this module deliberately): both
mechanisms consume *measured* quality only. A candidate with no recorded
evaluation evidence has quality 0.0 (the objective's missing-evidence credit),
can never displace a measured elite on a tie, and the ``EvolutionCycle`` QD
parent draw excludes it outright — novelty rewards behavioral difference, and
without the evidence gate it would reward *absent evidence* instead, which is
exactly the failure #853 forbids. With no recorded neighbors a novelty score
is 0.0, not "infinitely novel": no recorded behavior, no measured novelty.

Governance boundary: novelty and cell elites are intra-campaign selection
signals. They confer no promotion authority — activation still flows
exclusively through ``PopulationStore.promote_audited`` and the archive's
historical-retention gate.
"""

from __future__ import annotations

import math

from .diversity import trait_vector
from .types import PipelineGenome

#: Default k for the k-nearest-neighbor novelty metric. Small enough that a
#: few recorded behaviors give a real signal, large enough that one outlier
#: neighbor cannot manufacture novelty.
DEFAULT_NOVELTY_K = 5

#: Default MAP-Elites grid resolution per behavior dimension. 4 bins over each
#: structural dimension keeps cells meaningful at the population cap (200)
#: without exploding the elite bookkeeping.
DEFAULT_MAP_ELITES_BINS = 4


def behavior_descriptor(genome: PipelineGenome) -> tuple[float, ...]:
    """The candidate's behavior characterization: its structural trait vector.

    Rounded to a stable precision so the descriptor — and therefore novelty
    and cell placement — is a deterministic function of the genome, immune to
    float noise between cycles.
    """
    return tuple(round(v, 6) for v in trait_vector(genome))


def _euclidean(a: tuple[float, ...], b: tuple[float, ...]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b, strict=True)))


def novelty_score(
    descriptor: tuple[float, ...],
    recorded: list[tuple[float, ...]],
    k: int = DEFAULT_NOVELTY_K,
) -> float:
    """Mean distance to the k nearest recorded behaviors (novelty metric).

    ``recorded`` holds past + current-population descriptors (the candidate's
    own entry is excluded by the caller). Pessimistic floor: an empty record
    scores 0.0 — with no recorded behavior there is no measured novelty, and
    selection must not reward candidates for the absence of neighbors any more
    than for the absence of evidence.
    """
    if not recorded:
        return 0.0
    distances = sorted(_euclidean(descriptor, r) for r in recorded)
    nearest = distances[: max(1, k)]
    return sum(nearest) / len(nearest)


class NoveltyArchive:
    """Accumulated behavior record feeding the novelty metric.

    Append-only per campaign: every measured candidate's (id, descriptor) is
    recorded once, so later candidates are scored against everything the
    campaign has already seen — the "avoid local optima" memory the slice
    asks for. A candidate's own earlier entries are excluded by id when it is
    re-scored (no self-matching), but a *different* candidate with an
    identical descriptor still counts as a distance-0 neighbor: a clone is
    evidence of redundancy, not of novelty. Bookkeeping only; no selection or
    promotion authority.
    """

    def __init__(self, k: int = DEFAULT_NOVELTY_K) -> None:
        self._k = k
        self._entries: list[tuple[str, tuple[float, ...]]] = []

    def record(self, genome_id: str, descriptor: tuple[float, ...]) -> None:
        """Add one candidate's behavior to the record (idempotent per id)."""
        if not any(gid == genome_id for gid, _ in self._entries):
            self._entries.append((genome_id, descriptor))

    def novelty(
        self,
        genome_id: str,
        descriptor: tuple[float, ...],
        population: dict[str, tuple[float, ...]] | None = None,
    ) -> float:
        """Novelty of one candidate against the archive plus the current
        population's behaviors (its own entries excluded by id). Neighbors are
        merged by genome ID so a candidate present in both the archive and the
        population is counted once; distinct IDs with identical descriptors
        still each count as separate neighbors."""
        neighbors: dict[str, tuple[float, ...]] = {
            gid: d for gid, d in self._entries if gid != genome_id
        }
        if population:
            for gid, d in population.items():
                if gid != genome_id:
                    neighbors[gid] = d
        return novelty_score(descriptor, list(neighbors.values()), self._k)

    def __len__(self) -> int:
        return len(self._entries)


class MAPElitesGrid:
    """MAP-Elites archive: one elite per discretized behavior cell.

    ``dims`` names the behavior-descriptor indices that form the grid axes;
    ``bins`` is the resolution per axis. Admission is strict: a candidate
    becomes the cell elite only when its measured quality is *strictly greater*
    than the incumbent's — a missing-evidence candidate (quality 0.0) can hold
    an empty cell but never displace a measured one, and ties never overturn
    (pessimism over churn).
    """

    def __init__(
        self,
        dims: tuple[int, int],
        bins: int = DEFAULT_MAP_ELITES_BINS,
        lower_bounds: tuple[float, float] = (0.0, 0.0),
        upper_bounds: tuple[float, float] = (12.0, 12.0),
    ) -> None:
        if len(dims) != 2:
            raise ValueError("MAPElitesGrid supports exactly 2 behavior dimensions")
        if bins < 2:
            raise ValueError("MAPElitesGrid needs at least 2 bins per axis")
        self._dims = dims
        self._bins = bins
        self._lower = lower_bounds
        self._upper = upper_bounds
        self._elites: dict[tuple[int, int], tuple[str, float]] = {}

    def cell_of(self, descriptor: tuple[float, ...]) -> tuple[int, int]:
        """Discretize a descriptor into its grid cell (clamped to the grid)."""
        cell: list[int] = []
        for axis, dim in enumerate(self._dims):
            value = descriptor[dim] if dim < len(descriptor) else 0.0
            span = self._upper[axis] - self._lower[axis]
            if span <= 0.0:
                cell.append(0)
                continue
            normalized = (value - self._lower[axis]) / span
            idx = min(self._bins - 1, max(0, int(normalized * self._bins)))
            cell.append(idx)
        return (cell[0], cell[1])

    def record(self, genome_id: str, descriptor: tuple[float, ...], quality: float) -> bool:
        """Offer one candidate to the grid; True when it became the cell elite.

        ``quality`` must be the *measured*, gated quality (the caller passes
        ``FitnessComponents.capability_score``); missing evidence arrives as
        the pessimistic 0.0 and can only claim an empty cell.
        """
        cell = self.cell_of(descriptor)
        incumbent = self._elites.get(cell)
        if incumbent is None or quality > incumbent[1]:
            self._elites[cell] = (genome_id, quality)
            return True
        return False

    def elites(self) -> dict[tuple[int, int], tuple[str, float]]:
        """Read-only view of the current elite set (cell -> (genome id, quality))."""
        return dict(self._elites)
