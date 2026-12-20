---
inventory-delta:
  packages/maistro-core/tests: +35
---
# 3088-scorer-contract

Thirty-five node IDs added to `packages/maistro-core/tests/decisions/test_decision_scorer_contract.py`
(nine collected before, forty-four after) when the decision scorers stopped logging a softmax as
their selection probability, the sidecar scorer started validating its payload inside the fallback,
and the ONNX scorer's categorical inputs stopped depending on the per-process `hash()` salt. Nothing
was removed or moved between suites.

- Propensity (two tests): `test_deterministic_scorer_records_the_propensity_of_its_argmax_policy`
  and `test_onnx_scorer_records_the_propensity_of_its_argmax_policy` pin that a deterministic argmax
  records 1.0 for the option it picked.
- Sidecar payload (thirty-one node IDs):
  `test_sidecar_payload_that_is_not_a_scoring_answer_falls_back` has twenty-nine parameters, one per
  malformed payload shape (bad score, confidence, family, options, option ids, reasons, chosen id,
  propensity and body), each of which must fall back to the deterministic scorer rather than raise;
  `test_sidecar_fallback_reason_and_log_do_not_echo_the_payload` and
  `test_sidecar_answer_without_optional_fields_is_still_used` pin the no-echo rule and the defaults.
- ONNX inputs (two tests): `test_onnx_model_input_is_identical_under_different_hash_seeds` builds
  the model input in subprocesses under four `PYTHONHASHSEED` values, and
  `test_onnx_context_features_are_a_fixed_function_of_the_context` pins the encoding's values.
