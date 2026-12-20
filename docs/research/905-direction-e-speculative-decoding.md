# M8-F5(E) research note — speculative decoding/inference

Slice: [#2979](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2979)
(`unleafed-directions-disposition`). Epic: [#905](https://github.com/Agent-StrongHold/Project-mAIstro/issues/905).
Initiative: #879. Direction E of the [epic note](905-inference-systems-open-model-fleets-caching-batching-specialization.md)'s
candidate table; this note gives the direction its leaf disposition.

## Leaf question

Can a *gateway-side* speculative engine deliver acceptance-rate gains behind
the unchanged OpenAI-compat seam, without changing the Invocation contract?
The epic note's framing: if yes, the seam rule is satisfiable without product
code; if not, the direction couples to engine internals and dead-ends at
REJECT.

## State at head (evidence, not assumptions)

Head `a2d6ae9cb1`, verified 2026-12-20 by absence scan and code reading:

- **No draft/target pairing and no engine config exist.** The only
  `speculative` matches in shipped `packages/*/src` are
  `maistro.decisions.speculative` (`SpeculativeBuffer`) and its single
  consumer `maistro.decisions.routing` (import at `routing.py:17`). That is a
  **decision-layer cheap-tier prefill buffer** — a 50 ms latency-hiding window
  that buffers tokens/tool intents while the routing decision settles
  (`speculative.py:7-53`, `routing.py:292-336`) — not token-level draft/target
  decoding, and a different mechanism from leaf
  [#917](917-speculative-parallel-model-calls.md)'s speculative *parallel
  model calls*. Conflating the three would misstate the tree.
- **The governed contract carries no draft surface — and needs none.**
  `ModelChatRequest`/`ModelChatResponse` and the gateway's OpenAI-shaped
  parsing (`capabilities/providers/llm_gateway.py`) have no draft-model,
  acceptance-rate, or verification field. Engine-side speculative decoding
  (vLLM, SGLang, llama.cpp all implement it inside the serving engine) is
  *transparent* to an OpenAI-compat client: gains land as lower per-token
  latency inside the same response shape, acceptance rates stay engine-internal.
  The comment at `builders/responses_callable.py:333` already names vLLM as an
  engine class reachable behind the seam; no engine is configured anywhere.
- **The framing question resolves positively on contract grounds:** a
  speculative-capable engine behind the unchanged OpenAI-compat seam requires
  **zero MAIstro product code**. The REJECT branch ("couples to engine
  internals") therefore does not fire — the coupling lives entirely
  engine-side, which is exactly where the epic's seam rule wants it.

## What is measurable now vs. not

- **Answerable from this head (answered above):** the contract question —
  the seam rule is satisfiable without product code.
- **Not answerable at this head, structurally:** whether gains actually
  materialize on MAIstro workloads. Two prerequisites are unmet: no
  speculative-capable engine is deployed anywhere in the tree, and the epic's
  throughput/tail-latency metrics are not readable from canonical records
  (`InvocationUsage`, `capabilities/invocation.py:112-130`, records units/
  cost/model/provider but **no duration field** — the measurement substrate
  slice `invocation-replay-telemetry` names is not landed). Fabricating an
  acceptance-rate number would violate the epic's honesty rule; none is
  claimed here.

## Metric sources

| Metric | Source | Status |
|---|---|---|
| Quality regression | fixed `RunEvalScore` rubric on the fleet matrix | pending real run |
| Throughput | canonical Invocation records | pending duration telemetry (slice 1) |
| Tail latency | per-entry Invocation durations | pending duration telemetry (slice 1) |
| Memory/accelerator | infra capability slot probe (`capabilities.slots.infra`), collection procedure recorded | pending real run |
| Operational complexity | counted in this note: zero new MAIstro processes/flags; one engine deployment + its draft model engine-side | counted |
| Provider portability | engine swap behind the unchanged seam; `quality/model-egress.json` stays at its 14 frozen modules | satisfied by construction |

## Disposition

**WATCH.** The contract question resolved in the direction's favor (the seam
rule is satisfiable with zero product code), but the gain question is
structurally unmeasurable at this head: no engine is configured, and realized
latency is not recorded on the canonical path. **INCUBATE** when a
speculative-capable engine entry competes in the #934 fleet matrix on real
infrastructure — same workloads, fixed quality rubric — and beats its dense
equivalent on tail latency at equal or better quality, with the
hardware-collection procedure recorded per the measurement contract.
**REJECT** if acceptance-rate gains prove unobservable without contract
changes, or if the engine-side operational cost (a second engine plus a draft
model) dominates the measured gain.

Seam rule: this direction adds no model-serving path, no flag, no engine
config, and no product code; the only MAIstro-side surface it could ever
touch is the fleet matrix's registry entries.
