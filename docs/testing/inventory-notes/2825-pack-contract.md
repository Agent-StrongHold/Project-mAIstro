---
inventory-delta:
  packages/maistro-core/tests: +61
---

# Test Inventory Note: #2825 Pack Contract

## Summary

Added comprehensive test suite for the Model Adaptation Pack Contract implementation in `packages/maistro-core/tests/factory/test_pack_contract.py`.

## Acceptance Criteria Coverage

| AC | Criterion | Test Class | Tests |
|----|-----------|------------|-------|
| AC-1 | Schema rejects unknown key, bad version, over-deep inheritance, missing eval | `TestSchemaValidation`, `TestInheritance` | 17 |
| AC-2 | Compile is deterministic: same inputs, same hash | `TestDeterministicCompilation` | 5 |
| AC-3 | Tier transitions gated with evidence, inferred pack cannot exercise write capability | `TestTierTransitions` | 8 |
| AC-4 | Registry refuses unregistered/harness-incompatible packs, logs audit events | `TestRegistryBehavior`, `TestInheritance` | 10 |
| AC-5 | Pack cannot grant capability caller lacks | `TestCapabilityNarrowing` | 5 |
| AC-6 | Selecting/promoting packs behave identically from UI, Agent, API | `TestSelectionPromotionParity` | 4 |

## Additional Tests

- `TestInheritance` (3 tests): Inheritance chain resolution, depth limits, no-inheritance case
- `TestMatchSelector` (4 tests): Binding selector matching logic
- `TestToolCallPolicy` (3 tests): Tool call format and repair policy
- `TestThinkingPolicy` (2 tests): Thinking effort configuration

Total: 61 tests added (58 initial + 3 repair tests).

## Repair additions (CI-repair round, 2026-12-12)

- `test_over_deep_inheritance_is_rejected_at_compile_time` / `test_inheritance_depth_limit_enforced`
  now assert **rejection** (PackRegistryError) instead of silent truncation; the depth-3
  boundary is pinned by `test_max_depth_chain_is_allowed` as allowed.
- `test_cyclic_inheritance_is_rejected`: a self-referencing pack is refused, not compiled
  against itself.
- `test_unregistered_parent_is_refused`: a pack extending an unregistered id raises
  PackNotFoundError (AC-4: the registry refuses unregistered packs).
- `test_inheritance_chain_resolution` additionally proves a nearer ancestor's overlay
  replaces the grandparent's section when the leaf does not redefine it.
- `test_hash_is_content_addressed` pins the resolved-content hash payload (manifest +
  effective tools + resolved prompt + versioned ancestor chain).
- The tier restriction is now enforced independently of caller grants: an inferred pack's
  write tool is stripped even from a write-authorized caller (AC-3).

## Implementation Files

- `packages/maistro-core/src/maistro/factory/pack_contract.py` — Contract implementation
- `packages/maistro-core/tests/factory/test_pack_contract.py` — Test suite

## Notes

The implementation uses string-constant classes instead of enums to satisfy the factory's "no execution lifecycle enum" constraint (`test_the_featureset_declares_no_execution_lifecycle`). All public APIs have proper type annotations to satisfy `test_exported_callers_are_annotated`.
