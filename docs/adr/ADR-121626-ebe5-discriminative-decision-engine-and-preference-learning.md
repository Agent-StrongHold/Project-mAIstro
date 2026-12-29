---
id: ADR-121626-ebe5
title: "Discriminative decision engine and per-user preference learning"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-16
accepted: 2026-12-16
history:
  - status: Proposed
    date: 2026-12-16
  - status: Accepted
    date: 2026-12-16
substrate:
  - maistro-engine#ADR-019
  - maistro-engine#ADR-038
  - maistro-engine#ADR-068
  - maistro-engine#ADR-074
  - maistro-engine#ADR-085
  - maistro-engine#ADR-089
  - maistro-engine#ADR-092326-7ed7
implements: []
related:
  - maistro-engine#ADR-007
  - maistro-engine#ADR-079
  - maistro-engine#ADR-070426-c4b2
  - maistro-engine#ADR-070426-ac56
  - maistro-engine#SPEC-121626-6522
  - maistro-engine#SPEC-121626-c4b4
  - maistro-engine#SPEC-121626-d7f3
  - maistro-engine#SPEC-121626-b26a
  - maistro-engine#ADR-121626-c306
  - maistro-engine#ADR-122826-b70a
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
  - boundary
tests:
  - packages/maistro-core/tests/decisions/test_decision_scorer_contract.py
  - packages/maistro-core/tests/decisions/test_linear_ts_personalization.py
  - packages/maistro-core/tests/decisions/test_nightly_refit_and_promotion.py
  - packages/maistro-core/tests/decisions/test_preference_store_twins.py
  - packages/maistro-core/tests/decisions/test_speculative_routing.py
  - packages/hive-conductor/backend/tests/test_decision_routing_routes.py
  - formal/models/test_decision_engine_invariants.py
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121626-ebe5: Discriminative decision engine and per-user preference learning

> [ADR-122826-b70a](ADR-122826-b70a-general-decision-learning-from-user-actions.md) proposes widening this
> record to every user decision and replacing conflict pruning with full-history training.

## Context

Workshop's persistent Workspace Agent thread must pick coordinator and delegation models
without busting prompt-cache warmth, adapt when users mount high-precision tool packs or ask
deceptively hard short prompts, and learn from overrides without per-user GPU fine-tunes.
Heuristic-only `router/scorer.py` and word-count clamps in `classifier/complexity.py` do not
encode propensity for unbiased replay, bounded exploration, or steerable UX feedback.
`ADR-007` covers prompt-variant Thompson sampling only; it is not LLM coordinator routing.

Target release track: v1.1 (`M2`) per `ROADMAP.md`; contracts and shadow mode may land earlier.

## Decision

1. **Non-autoregressive `DecisionScorer`** — Single forward-pass scoring (`choice`, `noul`,
   `score`) over dynamically discovered gateway models (criteria text, never hardcoded model
   IDs). Apache-2.0–compatible checkpoints and sidecars only; no CC BY-NC or commercial-restricted
   weights in the default distribution. Execution never blocks the asyncio event loop; hard timeout
   falls back to deterministic routing with logged reason.

2. **Cache-sticky two-trigger dispatch** — **Trigger 1:** re-score when mounted tools, widgets,
   or attached context fingerprint changes (update staged coordinator tier before typing).
   **Trigger 2:** on Send, run decision in parallel with speculative cheap-tier prefill, buffer
   stream/tool execution for ≤50 ms, abort before first token if escalating. Expensive tiers are
   never speculated in parallel.

3. **Per-user Linear Thompson Sampling residual** — Frozen global/base scorer supplies calibrated
   log-odds `z₀`; per-user head adds `θᵤᵀ φ(s,o)` with Thompson exploration on non-`P0` actions.
   ~37 KB/user in PostgreSQL (+ SQLite twin, session working memory, idempotent consolidate at
   session close). Instant rank-1 updates on overrides; nightly fresh CPU ridge refit with
   exponential loss weights `w(t)=max(w_min,e^{-λΔt})`, conflict pruning, 0.2× silent approvals,
   stratified rolling holdout + calibration-sentinel promotion gate (no promotion on regression).

4. **Policy and quota dominance** — `Policy Gate` and `router/filter.py` run strictly upstream.
   Learned utility enters `router/scorer.py` only as `exp(clip(β·u, -ln 2, +ln 2))`. Thompson
   exploration is disabled for `P0` and hard-gate actions. Warden, Sentinel, elevation, and budget
   caps are never weakened by preference learning.

## Consequences

### Positive

- Cache-sticky coordinator threads with measurable propensity logging for offline replay.
- Per-user adaptation without nightly per-user GPU LoRA farms.
- Workshop UX can expose reasons, model switchers, and reset without black-box routing.

### Negative / Trade-offs

- Additional sidecar/ONNX operational surface and `SECURITY.md` outbound classification.
- Shadow-mode period required before live traffic uses learned multipliers.
- Distillation of custom Maistro checkpoints remains optional follow-on work.

### Neutral

- Proposed model-registry ADRs (`ADR-079`, etc.) stay in `related` until accepted.