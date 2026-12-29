"""Scheduled nightly preference refit entrypoint."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace

from maistro.decisions.linear_ts import PREFERENCE_FEATURE_DIM
from maistro.decisions.refit import (
    RefitMetrics,
    evaluate_head,
    holdout_size,
    judge_promotion,
    ridge_refit,
)
from maistro.decisions.types import PreferenceHeadState
from maistro.protocols.decision import PreferenceStore

logger = logging.getLogger(__name__)


async def run_nightly_refit_for_user(
    store: PreferenceStore,
    user_id: str,
    *,
    feature_dim: int = PREFERENCE_FEATURE_DIM,
    baseline: RefitMetrics | None = None,
) -> tuple[PreferenceHeadState, bool]:
    """Refit user head and promote when sentinel allows.

    The candidate is judged against the head the user is served today, scored
    on the very holdout the candidate was scored on (SPEC-121626-6522 AC-5:
    promotion is blocked on holdout or ECE regression). A user with no saved
    head is served the neutral prior head the store hands back (zero ``theta``),
    so that head is the incumbent and a first head may not regress against it
    by more than the sentinel's margin. A caller-supplied ``baseline`` replaces
    the incumbent comparison. Every stored event is used. Feedback that leaves the
    holdout empty (fewer than two events) is no evidence either way, so the
    incumbent is kept. The reason for the verdict is logged.

    A promotion counts only once it is saved. The save is conditional on the
    version loaded here, so if anything wrote the head in the meantime the
    candidate is not promoted, the newer head is kept, and that is logged too.
    """
    events = await store.list_feedback_since(user_id, limit=None)
    state = await store.load_head(user_id)
    candidate_state, metrics = await asyncio.to_thread(
        ridge_refit, events, state, feature_dim=feature_dim
    )
    if baseline is None:
        base = evaluate_head(events, state, feature_dim=feature_dim)
        against = "incumbent head" if any(state.theta) else "neutral prior head"
    else:
        base, against = baseline, "supplied baseline"
    verdict = judge_promotion(metrics, base, against=against, holdout_events=holdout_size(events))
    logger.info("nightly refit user=%s: %s", user_id, verdict.reason)
    if not verdict.promoted:
        return candidate_state, False
    promoted_state = replace(candidate_state, promoted_revision=candidate_state.version)
    if not await store.save_head(user_id, promoted_state, expected_version=state.version):
        # Another writer (a feedback route's rank-1 update, another refit) moved the
        # head on since it was loaded. Its head stands; this candidate was fitted
        # against the older one, so it is dropped rather than written over it.
        logger.info(
            "nightly refit user=%s: not promoted: the head moved past version %d "
            "while the candidate was fitted, so the newer head was kept",
            user_id,
            state.version,
        )
        return candidate_state, False
    return promoted_state, True
