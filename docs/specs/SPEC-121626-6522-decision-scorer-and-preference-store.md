---
id: SPEC-121626-6522
title: "DecisionScorer, ContextEncoder, and PreferenceStore protocols"
repo: maistro-engine
kind: spec
status: AC Defined
created: 2026-12-16
accepted: 2026-12-16
history:
  - status: Proposed
    date: 2026-12-16
  - status: AC Defined
    date: 2026-12-16
substrate:
  - maistro-engine#ADR-019
  - maistro-engine#ADR-068
  - maistro-engine#ADR-085
  - maistro-engine#ADR-089
implements:
  - maistro-engine#ADR-121626-ebe5
related:
  - maistro-engine#ADR-007
  - maistro-engine#SPEC-121626-c4b4
  - maistro-engine#SPEC-121626-b26a
supersedes: []
blocks: []
blocked-by: []
contracts:
  - behavioral
tests:
  - packages/maistro-core/tests/decisions/test_decision_scorer_contract.py
  - packages/maistro-core/tests/decisions/test_linear_ts_personalization.py
  - packages/maistro-core/tests/decisions/test_nightly_refit_and_promotion.py
  - packages/maistro-core/tests/decisions/test_preference_store_twins.py
ac-modules:
  AC-1: maistro.decisions.scorer
  AC-3: maistro.decisions.executor
layer: Orchestration
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-121626-6522: DecisionScorer, ContextEncoder, and PreferenceStore protocols

## Context

`ADR-121626-ebe5` requires a typed scoring seam and durable per-user heads without blocking
the asyncio loop or bypassing policy filters. This spec defines protocols and persistence.

## Goals

- `maistro/protocols/decision.py` with `ContextEncoder`, `DecisionScorer`, `PreferenceStore`.
- `maistro/decisions/` implementations: deterministic fallback, ONNX CPU, HTTP sidecar, Linear-TS
  personalization, nightly refit, promotion gate.
- PostgreSQL + SQLite twins, Alembic migration, `quality/durable-table-retention.json` rows.
- Propensity logging hooks in `classifier/logging.py`.

## Non-goals

- Per-user nightly GPU LoRA training in production default.
- Bundling non-Apache-2.0 weights in the engine repository.

## Decision

### Types

- `ModelCandidate`: gateway-discovered id, provider metadata, tier label, cost hints (no static list).
- `DecisionContext`: workspace id, mounted tool pack hash, widget fingerprint, token budget hints,
  classifier features (including short-prompt complexity), scope axes (`ADR-068`).
- `ScoredOption`: `option_id`, `log_odds`, `confidence`, abstain flag, attribution reasons.
- `PreferenceHeadState`: global prior vector, per-user `θ`, covariance (TS), version, `updated_at`.

### Protocols

- `ContextEncoder.encode(ctx) -> FeatureVector`
- `DecisionScorer.score(ctx, candidates) -> ScoredDecision` (async; executor for CPU/ONNX)
- `PreferenceStore.load/save/consolidate_session/reset_user` with optimistic versioning.

### Storage

- Tables: `decision_preference_heads`, `decision_feedback_events` (propensity, reward, family).
- Session working memory: in-process until `consolidate_session` with idempotent version check.

## Acceptance criteria

Ticked criteria are proven by a passing test on a module something running
imports. The rest are not yet true of the product, and each says what is
missing.

- [x] **AC-1** (Dynamic catalog): Scoring accepts arbitrary runtime `ModelCandidate` lists; no
  code change when catalog changes.
<!-- ac-state: unproven AC-2 - the multiplier bound holds in router/scorer.py and decisions/utility.py (tested), but the coordinator returns the held coordinator without checking it is still among the candidates, and the sidecar scorer's chosen_id is not checked against them either -->
- [ ] **AC-2** (Policy & quota dominance): Filtered candidates never selected; utility
  multiplier in `[0.5, 2.0]`.
- [x] **AC-3** (Non-blocking & timeout): Scorer uses thread pool; >100 ms timeout →
  deterministic fallback with structured reason.
<!-- ac-state: unproven AC-4 - a record is written on both triggers (tested), but when the held coordinator overrides the scorer the logged propensity is the scorer's for a different option, and the records are kept only in process memory -->
- [ ] **AC-4** (Propensity logging): Each decision logs chosen option, propensity, reasons,
  family.
<!-- ac-state: unproven AC-5 - the rank-1 update runs on the feedback route, but nothing schedules the nightly refit (maistro.decisions.refit and .nightly have no importer), the refit is a single pass rather than a ridge solve, and its default promotion baseline is the candidate's own metrics -->
- [ ] **AC-5** (Learning & promotion): Rank-1 update on override; nightly refit applies decay,
  conflict prune, 0.2× silent approvals; promotion blocked on holdout or ECE regression.
<!-- ac-state: unproven AC-6 - the memory, SQLite and PostgreSQL stores pass one conformance suite, but no running path constructs a durable one: the Workspace service holds an in-memory store, so learned heads do not survive a restart -->
- [ ] **AC-6** (Persistence & reset): PG/SQLite twins agree; reset zeros user head to global
  prior.

## Testing

- Behavioral AC tests under `packages/maistro-core/tests/decisions/`.
- Formal invariants in `formal/models/test_decision_engine_invariants.py`.
- `router/scorer.py`, where the bounded multiplier enters the score, is already listed in
  `quality/mutation-critical-files.json`; the `maistro/decisions/` modules are not listed yet.

## Open questions

- Global LoRA refresh cadence remains optional (`SPEC-121626-b26a`).

## References

- `ADR-121626-ebe5`, `ADR-089`, `router/scorer.py`, `router/filter.py`