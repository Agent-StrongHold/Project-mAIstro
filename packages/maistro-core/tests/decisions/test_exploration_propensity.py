"""The selection probability of an explored choice (`maistro.decisions.propensity`).

The coordinator-level tests check the realistic case against the real draws; these
check the shapes the integration has to get right: options clipped to the same
point (ties, which go to the larger mean and then to the earlier option), an
option that is not drawn at all (a point mass), a nearly certain option (a steep
distribution), and an option that can never win.
"""

from __future__ import annotations

import math
import random

import pytest

from maistro.decisions.propensity import ExploredKey, explored_choice_probability
from maistro.decisions.utility import UTILITY_BOUND

pytestmark = [pytest.mark.contract("behavioral")]

_CONFIGURATIONS = {
    "cold-triplets": [ExploredKey(0.0, 0.0, 1.0)] * 3,
    "mixed": [
        ExploredKey(0.3, 0.2, 0.9),
        ExploredKey(0.1, -0.3, 1.2),
        ExploredKey(0.25, 0.0, 0.01),
        ExploredKey(-2.0, 0.0, 1.0),
    ],
    "point-mass-on-an-atom": [
        ExploredKey(0.0, 0.0, 0.0),
        ExploredKey(0.0, 0.5, 1.0),
        ExploredKey(2 * UTILITY_BOUND, -5.0, 1.0),
    ],
    "steep-near-twins": [ExploredKey(0.0, 0.0, 1e-4), ExploredKey(1e-5, 0.0, 1e-4)],
    # A pinned model listed after a neighbour the head rates a little lower: both
    # clip to the top together about a third of the time, and those ties are the
    # pinned model's.
    "capped-twins-the-later-preferred": [ExploredKey(0.0, 0.75, 1.0), ExploredKey(0.0, 1.0, 1.0)],
}


def _sample(keys: list[ExploredKey], rng: random.Random) -> int:
    """One draw of the ranking the coordinator runs: the largest key wins, a tie the larger mean."""
    values = [
        k.base
        + math.log(math.exp(max(-UTILITY_BOUND, min(UTILITY_BOUND, rng.gauss(k.mean, k.sd)))))
        for k in keys
    ]
    return max(range(len(keys)), key=lambda i: (values[i], keys[i].mean))


@pytest.mark.parametrize("name", sorted(_CONFIGURATIONS))
def test_the_choice_probabilities_of_every_option_sum_to_one(name: str) -> None:
    keys = _CONFIGURATIONS[name]
    probabilities = [explored_choice_probability(keys, i) for i in range(len(keys))]
    assert math.isclose(sum(probabilities), 1.0, abs_tol=1e-8)
    assert all(0.0 <= p <= 1.0 for p in probabilities)


@pytest.mark.parametrize("name", sorted(_CONFIGURATIONS))
def test_the_choice_probability_is_how_often_sampling_the_same_keys_picks_it(name: str) -> None:
    keys = _CONFIGURATIONS[name]
    rng = random.Random(20261217)
    draws = 20000
    counts = [0] * len(keys)
    for _ in range(draws):
        counts[_sample(keys, rng)] += 1
    for i, count in enumerate(counts):
        p = explored_choice_probability(keys, i)
        # Within four standard errors (and exact for an option that never wins).
        assert abs(count / draws - p) <= 4 * math.sqrt(p * (1 - p) / draws) + 1e-12


@pytest.mark.parametrize(
    ("means", "winner"),
    [((0.9, 1.0), 1), ((1.0, 0.9), 0), ((1.0, 1.0), 0)],
    ids=["later-rated-higher", "earlier-rated-higher", "rated-alike"],
)
def test_a_tie_at_the_cap_goes_to_the_option_the_head_rates_higher(
    means: tuple[float, float], winner: int
) -> None:
    # Nothing drawn, both past the cap: the keys are equal, so the head's own
    # utility decides, and only equal utilities fall back to catalog order.
    keys = [ExploredKey(0.0, mean, 0.0) for mean in means]
    assert keys[0].point() == keys[1].point()
    assert explored_choice_probability(keys, winner) == 1.0
    assert explored_choice_probability(keys, 1 - winner) == 0.0
