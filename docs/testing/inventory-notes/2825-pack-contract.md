---
inventory-delta:
  packages/maistro-core/tests: +58
---

# Test Inventory Note: #2825 Pack Contract

## Summary

Added comprehensive test suite for the Model Adaptation Pack Contract implementation in `packages/maistro-core/tests/factory/test_pack_contract.py`.

## Acceptance Criteria Coverage

| AC | Criterion | Test Class | Tests |
|----|-----------|------------|-------|
| AC-1 | Schema rejects unknown key, bad version, over-deep inheritance, missing eval | `TestSchemaValidation` | 14 |
| AC-2 | Compile is deterministic: same inputs, same hash | `TestDeterministicCompilation` | 5 |
| AC-3 | Tier transitions gated with evidence, inferred pack cannot exercise write capability | `TestTierTransitions` | 8 |
| AC-4 | Registry refuses unregistered/harness-incompatible packs, logs audit events | `TestRegistryBehavior` | 7 |
| AC-5 | Pack cannot grant capability caller lacks | `TestCapabilityNarrowing` | 5 |
| AC-6 | Selecting/promoting packs behave identically from UI, Agent, API | `TestSelectionPromotionParity` | 4 |

## Additional Tests

- `TestInheritance` (3 tests): Inheritance chain resolution, depth limits, no-inheritance case
- `TestMatchSelector` (4 tests): Binding selector matching logic
- `TestToolCallPolicy` (3 tests): Tool call format and repair policy
- `TestThinkingPolicy` (2 tests): Thinking effort configuration

Total: 58 tests added.

## Implementation Files

- `packages/maistro-core/src/maistro/factory/pack_contract.py` — Contract implementation
- `packages/maistro-core/tests/factory/test_pack_contract.py` — Test suite

## Notes

The implementation uses string-constant classes instead of enums to satisfy the factory's "no execution lifecycle enum" constraint (`test_the_featureset_declares_no_execution_lifecycle`). All public APIs have proper type annotations to satisfy `test_exported_callers_are_annotated`.
