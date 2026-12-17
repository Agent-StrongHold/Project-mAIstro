"""Scheduled nightly preference refit entrypoint."""

from __future__ import annotations

from maistro.decisions.refit import RefitMetrics, ridge_refit, should_promote
from maistro.decisions.types import PreferenceHeadState
from maistro.protocols.decision import PreferenceStore


async def run_nightly_refit_for_user(
    store: PreferenceStore,
    user_id: str,
    *,
    feature_dim: int = 8,
    baseline: RefitMetrics | None = None,
) -> tuple[PreferenceHeadState, bool]:
    """Refit user head and promote when sentinel allows."""
    events = await store.list_feedback_since(user_id)
    state = await store.load_head(user_id)
    candidate_state, metrics = ridge_refit(events, state, feature_dim=feature_dim)
    base = baseline or RefitMetrics(
        train_loss=metrics.train_loss, holdout_loss=metrics.holdout_loss, ece=0.0
    )
    promoted = should_promote(metrics, base)
    if promoted:
        candidate_state = PreferenceHeadState(
            theta=candidate_state.theta,
            precision=candidate_state.precision,
            version=candidate_state.version,
            global_prior=candidate_state.global_prior,
            updated_at=candidate_state.updated_at,
            promoted_revision=candidate_state.version,
        )
        await store.save_head(user_id, candidate_state, expected_version=state.version)
    return candidate_state, promoted
