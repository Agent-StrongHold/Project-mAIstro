# M8-F5(I) research note — provisioned-throughput saturation and admission

Slice: [#2979](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2979)
(`unleafed-directions-disposition`). Epic: [#905](https://github.com/Agent-StrongHold/Project-mAIstro/issues/905).
Initiative: #879. Direction I of the [epic note](905-inference-systems-open-model-fleets-caching-batching-specialization.md)'s
candidate table; this note gives the direction its leaf disposition.

## Leaf question

Does header-grounded cross-Workspace pacing measurably reduce 429/timeout
rates and tail latency under saturation vs. the current retry-and-backoff
behavior (P1 policies), without becoming a second execution authority? The
boundary rule: pacing may *delay* an egress attempt; it must never *decide*
run/node lifecycle — that stays with the canonical execution model.

## State at head (evidence, not assumptions)

Head `a2d6ae9cb1`, verified 2026-12-20. The epic note's "never joined /
zero consumers" framing is **stale in two ways**; this note is the corrected
state:

1. **A header-grounded pacer exists and is wired — on the research loop, not
   the governed path.** `LiteLLMCallable._post_with_pacing`
   (`builders/responses_callable.py`) reads the `llm_provider-*` upstream
   headers per [docs/model-rate-limit-headers.md](../model-rate-limit-headers.md)
   (`_RATE_HEADERS`, `responses_callable.py:300-329`), throttles 60 s ahead of
   predicted token/request-ceiling crossings (`_throttle_if_near_limit`,
   `responses_callable.py:421-441`), and backs off `Retry-After` on 429 for up
   to four attempts (`responses_callable.py:442-475`). Its behavior is pinned
   by
   `packages/maistro-core/tests/builders/interactive/test_responses_callable.py`
   (honours/caps/unparseable/no `Retry-After`, four-attempt exhaustion). Consumers: `maistro-rsi` (`local_loop`, `competitors`,
   `__main__`), `maistro-evolve` (`fixer_genome`), the builders agent loop and
   CLI TUI. The module is itself one of the 14 frozen direct-egress modules in
   `quality/model-egress.json`.
2. **`RateLimitCoordinator` is not consumerless on the governed path.** The
   gateway instantiates it (`capabilities/providers/llm_gateway.py:62`,
   scoped to the litellm gateway credential provider), records `Retry-After`
   from gateway 429 responses (`llm_gateway.py:337-345`), **refuses** dispatch
   while the window is active (`_raise_if_gateway_rate_limited` →
   `LlmHttpError 429`), and clears on the next success
   (`llm_gateway.py:363`). This is *reactive, refuse-based* coordination — one
   429 behind the curve — not proactive pacing.

Still true at head: `resilience.fallback`'s `FallbackChain` has zero shipped
consumers (exported from `resilience/__init__.py` only); run-admission 429
backpressure on task ingress is a distinct seam (Run concurrency, #1828); the
SLO burn-rate signal exists (`resilience/slo.py`, ADR-038 §4) with lifecycle
state in `quota/pacing.py`; and a **cross-Workspace, per-provider, proactive
pacing consumer on the governed path does not exist**.

## What is measurable now vs. not

- **Answerable now:** the structural state above — where pacing exists
  (research loop), where coordination exists (governed path, refuse-based),
  and where the join is still missing (governed-path proactive pacing).
- **Not answerable at this head, structurally:** the leaf's measurement
  (pacing vs. P1 retry under saturation). Two prerequisites are unmet: no
  real saturation-traffic harness exists for the governed path, and realized
  latency is not recorded on canonical records (`InvocationUsage` has no
  duration field, `capabilities/invocation.py:112-130` — the slice-1
  measurement substrate is not landed). No measured comparison is claimed
  here. The research-loop pacer's *measured* effect must not be transplanted
  as governed-path evidence: different seam, different traffic.

## Metric sources

| Metric | Source | Status |
|---|---|---|
| 429/timeout rates under saturation | governed-path run evidence vs. a recorded saturation procedure | pending real saturation harness |
| Tail latency | per-Invocation durations | pending duration telemetry (slice 1) |
| Throughput | canonical Invocation records | pending duration telemetry (slice 1) |
| Quality regression | terminal `RunStatus` + `RunEvalScore` (pacing must not change outcomes) | pending |
| Operational complexity | counted: governed-path pacer would add one cross-Workspace coordinator consumer + header parsing on the gateway response path | counted |
| Provider portability | header contract is router-agnostic by design (`docs/model-rate-limit-headers.md`); egress ledger unchanged | satisfied by construction |

## Disposition

**WATCH.** The primitives are joined further than the epic note recorded —
but the specific join the leaf question asks about (proactive, header-grounded,
cross-Workspace pacing on the governed path) still does not exist, and its
measurement is structurally blocked on the slice-1 telemetry substrate and a
real saturation harness. **INCUBATE** when a governed-path pacing experiment
on real saturation — recorded procedure, same traffic both arms — shows
reduced 429/timeout rates and tail improvement vs. the refuse-based baseline
at equal quality, **and** the experiment proves pacing only delays egress
(run/node lifecycle decisions stay with the canonical execution model). 
**REJECT** if pacing cannot beat reactive refusal + P1 retry on the observed
workload mix, or if it requires authority over run/node lifecycle the
canonical execution model reserves.

Seam rule: any future pacer is a *consumer* of gateway signals, never a
second execution authority; this note adds no pacer, no consumer, and no
product code.
