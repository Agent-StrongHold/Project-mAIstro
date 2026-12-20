# M8-F5(G) research note — LoRA / domain-specialized models

Slice: [#2979](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2979)
(`unleafed-directions-disposition`). Epic: [#905](https://github.com/Agent-StrongHold/Project-mAIstro/issues/905).
Initiative: #879. Direction G of the [epic note](905-inference-systems-open-model-fleets-caching-batching-specialization.md)'s
candidate table; this note gives the direction its leaf disposition.

## Leaf question

Measured specialization benefit vs. operational cost, with any specialized
variant routed through the Binding pin + registry entry (never a parallel
model path) — or REJECT/WATCH with the coupling risk recorded.

## State at head (evidence, not assumptions)

Head `a2d6ae9cb1`, verified 2026-12-20 by absence scan and code reading:

- **No adapter training, storage, or loading surface exists.** Zero matches
  for LoRA/adapter loading across shipped `packages/*/src`. A specialized
  variant is an *engine-side* artifact; MAIstro sees only its serving alias.
- **The routing mechanics the leaf requires already exist and are pinned by
  tests.** A specialized variant is a registry entry; a Binding pin
  (`binding.provider_name`) selects exactly that entry and outranks the
  request alias (`capabilities/model_chat.py:207,280-291`). The fail-closed
  edges are pinned in
  `packages/maistro-core/tests/capabilities/test_model_chat_egress.py`:
  - `test_binding_pin_refuses_before_setup_and_gateway` — an unregistered pin
    refuses ("register its metadata in the configured ProviderRegistry before
    using a Binding pin; gateway /model/new is not sufficient") and a pin
    must never consult the router;
  - `test_pinned_unavailable_model_refuses_without_fallback` — an unavailable
    pinned entry refuses rather than falling back to any other registered
    entry. No parallel model path is reachable through the pin.
- **The coupling risk, recorded:** specialization quality lives in the
  adapter artifact, which is engine-coupled (adapter file formats and serving
  semantics vary by engine/PEFT toolchain). MAIstro-side attribution is
  confounded — a deployment must prove the *specialized entry*, not the
  aliasing or the engine, produced any measured gain. This attribution
  burden is part of the leaf's measurement design, not a reason to route
  specialization outside the seam.

## What is measurable now vs. not

- **Answerable now:** the *routing* question — specialized variants ride the
  governed seam with no parallel path (existing pinned tests above).
- **Not answerable at this head, structurally:** specialization benefit vs.
  operational cost. No adapter pipeline, serving endpoint, or training
  surface exists; realized latency is not recorded on the canonical path
  (`InvocationUsage` has no duration field,
  `capabilities/invocation.py:112-130`). No benefit number is claimed here.

## Metric sources

| Metric | Source | Status |
|---|---|---|
| Quality (specialized vs. parent rubric) | fixed pre-registered rubric over governed-path runs of the pinned variant vs. its parent entry | pending real adapter serving |
| Throughput | canonical Invocation records | pending duration telemetry (slice 1) |
| Tail latency | per-entry Invocation durations | pending duration telemetry (slice 1) |
| Memory/accelerator | infra capability slot probe on the serving host; adapter weights dominate | pending real run |
| Operational complexity | counted in this note — the largest of the five directions: adapter training pipeline + serving endpoint + registry entry + Binding config, each a distinct artifact to keep in sync | counted |
| Provider portability | registry alias is portable; the adapter artifact is **not** (engine-coupled formats) — the weakest portability of the five directions | declared, structural |

## Disposition

**WATCH.** Routing through the seam is proven and fail-closed; specialization
benefit is unmeasured and the operational cost is real but unquantified.
**INCUBATE** when a real specialized entry is measured against its parent
entry on a fixed rubric — adapter artifact pinned and versioned, operational
cost (training pipeline, serving endpoint, sync burden) counted — and the
benefit survives honest accounting. **REJECT** if no reusable specialization
case exists where measured benefit exceeds the adapter pipeline's operational
cost, or if specialization can only be served by leaving the governed seam.

Seam rule: the Binding pin + registry entry is the only sanctioned route for
a specialized variant; this note adds no model-serving path, no adapter
surface, and no product code.
