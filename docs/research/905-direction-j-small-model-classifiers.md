# M8-F5(J) research note — small-model routers / tool classifiers

Slice: [#2979](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2979)
(`unleafed-directions-disposition`). Epic: [#905](https://github.com/Agent-StrongHold/Project-mAIstro/issues/905).
Initiative: #879. Direction J of the [epic note](905-inference-systems-open-model-fleets-caching-batching-specialization.md)'s
candidate table; this note gives the direction its leaf disposition.

## Leaf question

Does a small local classifier match keyword+LLM classification quality at
lower latency/cost, with its error profile inside the same escalation path
(ambiguous → LLM → human)? Baseline: the shipped keyword+LLM pipeline on
recorded traffic.

## State at head (evidence, not assumptions)

Head `a2d6ae9cb1`, verified 2026-12-20. One stale claim corrected; two
structural facts the epic note did not record:

1. **The shipped classification pipeline is keyword-only — the LLM fallback
   is wired but inert.** The pipeline is keyword scoring → complexity/priority
   → LLM fallback when the best keyword score is below
   `LLM_FALLBACK_THRESHOLD = 3.0` (`classifier/engine.py:18,96`,
   `classifier/llm_fallback.py`). But the shipped container constructs
   `ClassifierEngine()` with **no arguments** (`container.py:3180`), so
   `self._llm is None` and phase 2 never fires. There is therefore **no
   LLM-fallback cost to save** in shipped behavior — the leaf question's
   baseline is cheaper than the epic note assumed. Pinned by the structural
   probe
   (`packages/maistro-core/tests/research/test_m8f5_unleafed_directions_structure.py`,
   class `TestClassifierKeywordOnlyShippedBehavior`): ambiguous
   input (two intents scored, none ≥ 3.0) through the shipped-default engine
   keeps `classified_by="keywords"` and falls through to the keyword default
   with zero model calls.
2. **The escalation path in code is ambiguous → LLM → keyword default; the
   "→ human" step lives outside the classifier.** When the LLM fallback
   fails or returns an invalid category, the keyword result is retained
   (`engine.py:96-100`); no human-escalation step exists inside the
   classifier. Any small-model replacement must preserve this exact fall-through
   behavior, not invent a new escalation authority.
3. **The replacement route rides the governed seam by construction.** The
   classifier's LLM phase consumes the `LLMClient` protocol
   (`protocols/llm.py:12`); the canonical implementation is
   `GovernedLLMClient` (`capabilities/model_chat.py:307`), which sends every
   completion through `AdmittedModelCalls` (Binding → Invocation → approved
   Provider). A small local classifier would enter as a registry entry
   (local/OpenAI-compat endpoint) behind the same governed egress — never a
   parallel classification path.

## What is measurable now vs. not

- **Answerable now:** the structural state above — the shipped baseline is
  keyword-only, the replacement route exists inside the governed seam, and
  the escalation contract is exactly the fall-through the engine implements.
- **Not answerable at this head, structurally:** the leaf's measurement
  (agreement, latency, cost on recorded traffic). The replay corpus the
  measurement contract names (slice `invocation-replay-telemetry`) is not
  landed — no recorded-traffic corpus exists to replay. No agreement or
  latency number is claimed here.

## Metric sources

| Metric | Source | Status |
|---|---|---|
| Classification agreement | replayed recorded traffic vs. the keyword-only shipped baseline and the keyword+LLM variant | pending slice-1 corpus |
| Latency / cost | per-Invocation durations + cost on the classifier's own governed egress | pending duration telemetry (slice 1) |
| Throughput | canonical Invocation records | pending |
| Operational complexity | counted: one local registry entry + its serving endpoint; *removes* nothing in shipped behavior (nothing runs today) | counted |
| Quality regression | escalation-path conformance: ambiguous fall-through preserved, `classified_by` attribution intact | rubric fixed here, measurement pending |
| Provider portability | local classifier behind the OpenAI-compat seam; egress ledger unchanged (14 frozen modules) | satisfied by construction |

## Disposition

**WATCH.** The structural answer is complete: the shipped baseline is
keyword-only (cheaper than assumed), the replacement route exists on the
governed seam, and the escalation contract is pinned. The benefit question is
structurally unmeasurable until the replay corpus exists. **INCUBATE** when
the slice-1 corpus lands and a small local classifier entry is measured on
recorded traffic — agreement at least equal to the keyword-only baseline at
lower latency/cost, error profile inside the same fall-through escalation
path. **REJECT** if no local classifier meets keyword-only agreement at lower
latency/cost, or if the keyword-only baseline already saturates the accuracy
the escalation path needs (making any classifier addition pure operational
cost).

Seam rule: a small-model classifier is an injected `LLMClient` behind the
governed egress, never a parallel classification authority; this note adds no
classifier, no client, and no product code.
