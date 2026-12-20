# M8-F5(F) research note — quantization trade-offs for agent/tool use

Slice: [#2979](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2979)
(`unleafed-directions-disposition`). Epic: [#905](https://github.com/Agent-StrongHold/Project-mAIstro/issues/905).
Initiative: #879. Direction F of the [epic note](905-inference-systems-open-model-fleets-caching-batching-specialization.md)'s
candidate table; this note gives the direction its leaf disposition.

## Leaf question

Do quantized variants of open-weight fleet members hold tool-call validity
and quality on canonical workloads at their cost/latency points? Baseline:
unquantized variants on the same registry.

## State at head (evidence, not assumptions)

Head `a2d6ae9cb1`, verified 2026-12-20:

- **`ModelMetadata` has no quantization field — and needs none.**
  `providers/types.py:12-30` carries name, provider, cost scalars, latency,
  tier, capability flags, context ceiling, and the `fallback_to` chain. A
  quantized variant therefore enters a fleet as a **distinct registry entry**
  whose operator-declared scalars differ from its parent — exactly the
  mechanism the epic note anticipated — with zero code changes.
- **The YAML path accepts same-family variant fleets.** `load_provider_config`
  (`providers/config.py:27-58`) parses any `models` entry by name and scalars;
  a variant name like `qwen2.5:7b-q4_K_M` is just another entry. Pinned by the
  structural probe
  (`packages/maistro-core/tests/research/test_m8f5_unleafed_directions_structure.py`,
  class `TestVariantFleetRegistryMechanics`):
  - F1 — a parent + quantized-variant + specialized-variant fleet loads as
    three distinct entries with independent scalars;
  - F2 — a cost ceiling elects the cheaper variant while the parent stays
    eligible (budget is a ceiling, not a ranking);
  - F3 — availability is per-entry: marking the variant unavailable reroutes
    unpinned selection without touching the parent, and the variant is
    reachable through the parent's declared `fallback_to` chain;
  - F4 — `scope` can confine selection to the variant family, and an empty
    scope elects nothing (`_in_scope`, `providers/router.py:16`).
- **The tool-call validity surface is reachable.** `request.tools`/
  `tool_choice` flow through the governed path with an explicit capability
  check (`capabilities/model_chat.py:171` refuses adapter providers that do
  not declare `tools`), so the leaf's tool-call-validity rubric has a real
  measurement point on the same fleet matrix #934 uses.

## What is measurable now vs. not

- **Answerable now:** the *mechanism* — variants ride the existing registry/
  router seam with no schema or code change (probes F1–F4 above).
- **Not answerable at this head, structurally:** whether quantized variants
  actually hold tool-call validity and quality. No quantized endpoint is
  deployed or reachable in this environment, and realized latency is not
  recorded on the canonical path (`InvocationUsage` has no duration field,
  `capabilities/invocation.py:112-130`). The probes prove registry mechanics
  only and must **never** be quoted as model-quality evidence; no quality
  number is claimed here.

## Metric sources

| Metric | Source | Status |
|---|---|---|
| Quality (tool-call validity + rubric) | governed-path `tools`/`tool_choice` runs scored on a fixed pre-registered rubric | pending real quantized endpoints |
| Throughput | canonical Invocation records | pending duration telemetry (slice 1) |
| Tail latency | per-entry Invocation durations | pending duration telemetry (slice 1) |
| Memory/accelerator | infra capability slot probe on the host serving the variant | pending real run |
| Operational complexity | counted in this note: zero code, one registry entry + its serving endpoint per variant | counted |
| Provider portability | registry `provider` field per entry; `quality/model-egress.json` unchanged (14 frozen modules) | satisfied by construction |

## Disposition

**WATCH.** The mechanism is proven and costs nothing; the benefit is
unmeasured and cannot be measured without real quantized endpoints and
realized-latency telemetry. **INCUBATE** when quantized entries are measured
on the fleet matrix against their unquantized parents — tool-call validity
within a fixed rubric, at the variants' declared cost/latency points — with
hardware numbers collected per the probe procedure. **REJECT** if no
size/quantization point holds tool-call validity at a useful operating point
on canonical workloads.

Seam rule: variants are registry entries behind the single governed seam; this
note adds no model-serving path, no schema change, and no product code.
