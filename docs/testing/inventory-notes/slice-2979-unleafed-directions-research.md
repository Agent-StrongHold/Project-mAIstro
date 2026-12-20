---
inventory-delta:
  packages/maistro-core/tests: +9
---
# slice-2979-unleafed-directions-research

Added
`packages/maistro-core/tests/research/test_m8f5_unleafed_directions_structure.py`
(+9 tests, 0 removed) pinning the structural claims the slice #2979 research
notes (`docs/research/905-direction-*.md`, epic #905 directions E/F/G/I/J)
rest on:

- F (quantization) — a quantized/specialized variant is a distinct registry
  entry with no `ModelMetadata` schema change: same-family variant fleet
  loads through the YAML path (`load_provider_registry`), a latency-budget
  ceiling elects the variant over its parent, availability is per-entry
  (variant down → refuse rather than widen to the slower parent; restore →
  re-elect), the variant is reachable through the parent's declared
  `fallback_to` chain, and `scope` confines selection to the variant family
  while an empty scope elects nothing.
- G (LoRA pin routing) — a Binding pin naming a specialized variant refuses
  when the entry is unavailable ("does not fall back") instead of letting a
  sibling registry entry absorb the traffic, and an unregistered variant pin
  fails closed with the registration guidance (pin never consults the
  router; registry authority).
- J (small-model classifiers) — the shipped-default `ClassifierEngine()` is
  keyword-only: ambiguous input (two intents scored, none ≥
  `LLM_FALLBACK_THRESHOLD`) retains `classified_by="keywords"`, falls through
  to the `"chat"` default with zero model calls, and the threshold constant
  plus the engine's two-positive-score ambiguity rule are pinned.

All probes are structural/behavioral checks of reachable production code;
they measure no model and claim no quality evidence (the honesty rule the
notes carry).
