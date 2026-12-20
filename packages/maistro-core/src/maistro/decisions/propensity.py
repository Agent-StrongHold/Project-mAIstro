"""The probability that an exploration draw picks the option it picked.

The routing coordinator's Send trigger ranks each option by

    key(o) = log_odds(o) + ln m(o),    m(o) = exp(clip(β·θ̃ₒᵀφ(o), ±ln 2)),

where θ̃ₒ is a fresh Thompson draw for each option (`LinearThompsonSamplingHead.
sample_multiplier`), and takes the option with the largest key. A replay record
of that choice needs the probability that this policy picks the option it did
pick: an inverse-propensity weight is 1/p, so a wrong p biases every estimate
built on the records.

Each option's β·θ̃ᵀφ is normal (`LinearThompsonSamplingHead.exploration_moments`)
and the draws are independent across options, so each key has its own
one-dimensional distribution: a normal clipped at ±ln 2, which puts a point mass
at log_odds ± ln 2 and a density between them. Two options clipped to the same
point tie exactly, and the ranking gives a tie to the option with the larger
mean β·θᵀφ (the head's own utility, undrawn and unclipped), then to the earlier
option. Writing j ≻ k when j takes a tie from k,

    P(k is chosen) = E[ Π_{j≻k} P(key_j < key_k) · Π_{k≻j} P(key_j ≤ key_k) ].

The expectation over key_k is its point masses plus a one-dimensional integral
over its density. The integral is taken by adaptive Simpson quadrature on pieces
cut wherever another option has a point mass (so no piece holds a jump) and at
every standard deviation of the density (so no piece is wider than one). The
absolute error is below 1e-8. Nothing is sampled, so the answer is
deterministic.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import pairwise

from maistro.decisions.utility import UTILITY_BOUND

#: Where a clipped draw puts a key, relative to its log-odds, computed the way the
#: ranking computes it (`log(exp(±bound))`), so a tie in the ranking is a tie here.
_LOW = math.log(math.exp(-UTILITY_BOUND))
_HIGH = math.log(math.exp(UTILITY_BOUND))
#: The density is integrated over this many standard deviations either side of
#: its centre; the probability outside is below 2e-15.
_SPAN_SDS = 8
#: Absolute error allowed over one option's whole density integral.
_TOLERANCE = 1e-10
#: Every piece is split at least this often, and never more than the cap.
_MIN_DEPTH = 2
_MAX_DEPTH = 40


def _normal_cdf(z: float) -> float:
    return 0.5 * math.erfc(-z / math.sqrt(2.0))


def _normal_pdf(z: float) -> float:
    return math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)


@dataclass(frozen=True, slots=True)
class ExploredKey:
    """One option's ranking key: ``base + clip(w, ±ln 2)`` with ``w ~ N(mean, sd²)``.

    ``base`` is the scorer's log-odds and ``mean``/``sd`` are the head's
    exploration moments. With ``sd`` 0 nothing is drawn and the key is one point.
    """

    base: float
    mean: float
    sd: float

    @property
    def low(self) -> float:
        return self.base + _LOW

    @property
    def high(self) -> float:
        return self.base + _HIGH

    def point(self) -> float:
        """The key when nothing is drawn."""
        clipped = max(-UTILITY_BOUND, min(UTILITY_BOUND, self.mean))
        return self.base + math.log(math.exp(clipped))

    def atoms(self) -> list[tuple[float, float]]:
        """Each point the key lands on with positive probability, and that probability."""
        if self.sd == 0.0:
            return [(self.point(), 1.0)]
        return [
            (self.low, _normal_cdf((-UTILITY_BOUND - self.mean) / self.sd)),
            (self.high, _normal_cdf((self.mean - UTILITY_BOUND) / self.sd)),
        ]

    def below(self, x: float) -> float:
        """P(key < x)."""
        if self.sd == 0.0:
            return 1.0 if self.point() < x else 0.0
        if x <= self.low:
            return 0.0
        if x > self.high:
            return 1.0
        return _normal_cdf((x - self.base - self.mean) / self.sd)

    def at_most(self, x: float) -> float:
        """P(key <= x)."""
        if self.sd == 0.0:
            return 1.0 if self.point() <= x else 0.0
        if x < self.low:
            return 0.0
        if x >= self.high:
            return 1.0
        return _normal_cdf((x - self.base - self.mean) / self.sd)


def explored_choice_probability(keys: Sequence[ExploredKey], chosen: int) -> float:
    """P(``keys[chosen]`` ranks first), the keys drawn independently.

    The largest key ranks first. A tie goes to the larger ``mean``, and between
    equal means to the earlier key, exactly as the routing coordinator ranks.
    """
    target = keys[chosen]
    # The keys that would take a tie from the target, and those it takes one from.
    stronger: list[ExploredKey] = []
    weaker: list[ExploredKey] = []
    for index, key in enumerate(keys):
        if index != chosen:
            takes_tie = (key.mean, -index) > (target.mean, -chosen)
            (stronger if takes_tie else weaker).append(key)

    def wins_at(x: float) -> float:
        p = 1.0
        for key in stronger:
            p *= key.below(x)
        for key in weaker:
            p *= key.at_most(x)
        return p

    total = sum(mass * wins_at(x) for x, mass in target.atoms())
    if target.sd > 0.0:
        total += _density_part(target, [*stronger, *weaker])
    return min(1.0, max(0.0, total))


def _density_part(target: ExploredKey, others: list[ExploredKey]) -> float:
    """∫ density(x) · P(every other key ≤ x) dx over the target's unclipped range.

    Ties have no probability inside a piece (no other option has a point mass
    there), so order does not matter here; at a piece's edge the limit from
    inside the piece is used.
    """
    centre = target.base + target.mean
    lo = max(target.low, centre - _SPAN_SDS * target.sd)
    hi = min(target.high, centre + _SPAN_SDS * target.sd)
    if lo >= hi:
        return 0.0
    cuts = {lo, hi}
    cuts.update(x for key in others for x, _mass in key.atoms() if lo < x < hi)
    for step in range(-_SPAN_SDS, _SPAN_SDS + 1):
        x = centre + step * target.sd
        if lo < x < hi:
            cuts.add(x)
    edges = sorted(cuts)

    def density(x: float) -> float:
        return _normal_pdf((x - centre) / target.sd) / target.sd

    def from_right(x: float) -> float:
        return density(x) * math.prod(key.at_most(x) for key in others)

    def from_left(x: float) -> float:
        return density(x) * math.prod(key.below(x) for key in others)

    width = hi - lo
    return sum(
        _adaptive_simpson(
            from_right, a, b, from_right(a), from_left(b), _TOLERANCE * (b - a) / width
        )
        for a, b in pairwise(edges)
    )


def _adaptive_simpson(
    f: Callable[[float], float], a: float, b: float, fa: float, fb: float, tolerance: float
) -> float:
    """∫ f over [a, b], given the limits of f at the ends from inside the interval."""
    fm = f((a + b) / 2)
    stack = [(a, b, fa, fm, fb, (b - a) / 6 * (fa + 4 * fm + fb), tolerance, 0)]
    total = 0.0
    while stack:
        a, b, fa, fm, fb, whole, tol, depth = stack.pop()
        m = (a + b) / 2
        flm = f((a + m) / 2)
        frm = f((m + b) / 2)
        left = (m - a) / 6 * (fa + 4 * flm + fm)
        right = (b - m) / 6 * (fm + 4 * frm + fb)
        error = left + right - whole
        if depth >= _MAX_DEPTH or (depth >= _MIN_DEPTH and abs(error) <= 15 * tol):
            total += left + right + error / 15
            continue
        stack.append((a, m, fa, flm, fm, left, tol / 2, depth + 1))
        stack.append((m, b, fm, frm, fb, right, tol / 2, depth + 1))
    return total
