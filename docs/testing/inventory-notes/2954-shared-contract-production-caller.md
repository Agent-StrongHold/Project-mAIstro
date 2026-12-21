---
inventory-delta:
  packages/maistro-rsi/tests: +1
---
# 2954-shared-contract-production-caller

Added
`packages/maistro-rsi/tests/test_canonical_convergence_wiring.py::TestLocalLoopCanonicalWiring::test_the_review_pass_mints_shared_records_through_the_production_caller`
(+1 test, 0 removed) for issue #2954 (epic #552, slice `rsi-governed-promotion`).

The shared-governance CODE promotion record was previously exercised only at
unit level: `record_kept_promotion` through direct calls
(`test_rsi_promotion_contract.py`) and `_shared_contract_leg` called directly
with synthetic outcomes (`test_canonical_convergence_wiring.py`). The issue's
evidence rule — "a model test is not proof until the audited transition is
exercised by a production caller" — was unmet for the minting transition.

The new test drives the full production caller: `LocalRsiLoop.run()` with a
real canonical-provenance adapter (`RsiCycleProvenance` over `InMemoryRunStore`)
and a decisive (composite 0.9 > mechanical floor) scorecard, through the final
checkpoint review pass (`_review_promotions` → `_review_one_promotion` →
`_record` → `_shared_contract_leg` → the real shared contract), and asserts:

- the durable promotion record on disk embeds the minting result
  (`decision.shared_contract.status == "recorded"` with policy, authority, and
  version) for both promotions;
- the minted shared records chain versions (v1 → v2) and cite the canonical
  evaluation Runs each cycle recorded — the cited ids exist in the run store
  with status `COMPLETED` (never fabricated);
- evaluator provenance (`evaluator_oracle` digest the loop really computed via
  the #109 integrity check, plus the trace-note version) is carried on the
  record's evidence;
- base/head content hashes are the real commit shas (v1 built on the baseline's
  starting head, v2 built exactly on v1);
- the recorded authority is the mechanical policy (`rsi-mechanical-policy-v1`),
  never the authoring path (`rsi`);
- rollback metadata names the prior version as the target, reversal is
  available, and the mechanism is `REVERSAL_MECHANISM_BY_SCOPE[CODE]`.

A mutation check was run against the regression this test names: disconnecting
`decision["shared_contract"] = self._shared_contract_leg(...)` in
`local_loop.py` makes the test fail with `KeyError: 'shared_contract'`; the
production code was restored after the check.
