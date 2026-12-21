---
inventory-delta:
  packages/maistro-turing/tests: +4
---
# 2948-vulture-ledger-repair

CI-repair round for the `exact-debt-ledger` gate on the #2948 lane: the
`controls.py`/`self_edit.py` slice surface shipped nine vulture identities that
were never banked, and the slice's references had made ten banked identities
stale. The repair makes the flagged surface genuinely reachable instead of
banking it (a candidate cannot authorize its own new debt — the grant must be
landed at the base first):

- **Budget refusal audit detail** — `BudgetLedger.charge_producer_run` /
  `charge_memory_write` refusals now report what the activation had already
  charged (`BudgetExhaustedError` gained an optional `detail`; `bound` is
  unchanged). Test: `test_refusal_message_reports_what_the_activation_already_spent`.
- **Journal record integrity** — `ProducerRunRecord.__post_init__` refuses a
  naive `ran_at`, an `output_head` beyond the journal's 200-character bound,
  and an excerpt longer than the recorded `output_chars`. Test:
  `test_refuses_ambiguous_or_malformed_audit_records`.
- **Uninstall record integrity** — `TuringSelfEditUninstall.__post_init__`
  refuses a naive `uninstalled_at`, the same discipline the activation
  envelope applies to every recorded datetime. Test:
  `test_rejects_naive_uninstall_timestamp`.
- **Operator reversal seam** — `uninstall_turing_self_edit(install, ...)`, the
  module-level counterpart of `install_turing_self_edit`, delegating to the
  install's own `uninstall()`; exported from the package. Test:
  `test_module_level_reversal_matches_the_install_seam`.

Two redundant composition sugar methods were removed from
`AutonomousProducerCycle` (`budgeted_memory` / `sandboxed_provider`): the
enforcement seams they wrapped (`BudgetedMemoryBridge`, `SandboxedProvider`)
stay the exported API, and the two affected tests now compose through
`cycle.ledger` / `cycle.sandbox` directly with identical semantics. No test
was removed; net +4.
