---
inventory-delta:
  packages/maistro-core/tests: +9
---
# auto-2704-2704-m7-commercial-decision-r-1-c1e5

Epic #2704 slice 1 (`m7-commercial-decision-records`) adds one file,
`packages/maistro-core/tests/fitness/test_m7_commercial_boundary.py`, and removes
nothing. All six node IDs are new architecture-fitness cases, collected into the
`maistro-core` suite (verified with `check-suite-inventory.py --suite
packages/maistro-core/tests`).

| Node | What it holds |
|---|---|
| `test_graph_runtime_exists` | anti-vacuity: all five execution-spine packages (`graph`, `scheduling`, `runs`, `tasks`, `orchestrator`) are non-empty and the graph executor is where the record says, so the boundary test below cannot pass by scanning nothing |
| `test_graph_runtime_has_no_commercial_dependency` | epic AC "no commercial dependencies in graph runtime", executed over the AST of the whole execution spine — 161 modules, 24 commercial tokens, 6 commercial module roots, both import spellings (`import x.y` and `from x import y`) |
| `test_no_decision_gated_commercial_values_are_banked_in_production` | slice AC "no trial durations, credit amounts, or reward amounts in production code" — 1 396 production files; also run against the four sibling M7 lanes' trees (zero findings, including the #2708 lane's configuration-driven `maistro/policy/trial.py`) and re-run against the develop tip `82810ee544` after the referral/adoption lanes landed there (#2731/#2735/#2736, 1 490 production files): zero findings |
| `test_fitness_detector_catches_a_planted_commercial_dependency` | red-proof: module import, package-qualified import and minted commercial state each fail the gate |
| `test_execution_vocabulary_is_not_commercial` | anti-false-positive: `settle_*`, `WorkspaceMembership*`, `*promotion*`, `PlanOutput` are execution words, not commercial ones, and prose is not scanned |
| `test_gated_value_detector_separates_literals_from_configuration` | a banked literal fails; the same name read from configuration is the required shape (`GAUNTLET_TRIAL_PURPOSE`, `TIER_WEIGHTS` stay legal). The name gate keys on the *thing being set*: a name whose final word is a value unit (`TRIAL_DAYS`, `REFERRAL_REWARD_CREDITS`, `QUALIFYING_PAID_MONTHS`) or a bare `FREE_TRIAL`/`FREE_CREDITS` flag is gated; status and reason names (`REASON_FREE_TRIAL_ONLY`, `TRIAL_STARTED` — the vocabulary the referral lanes shipped on develop) and provider-quota rate-plan names (`FREE_MODEL_RPD_WITH_CREDITS`, the #718 surface) are not gated |

Repair-round additions (same lane, +3 in
`packages/maistro-core/tests/workspaces/referral_attribution/test_referral_attribution.py`):
the gate's second re-measurement caught a real regression on the refreshed develop base
`eba7d05afd` — #2732's attribution model banked its provenance expiry window as the literal
`DEFAULT_REFERRAL_EXPIRY_DAYS = 30`. The repair moves the value behind
`MAISTRO_REFERRAL_EXPIRY_DAYS` configuration at the D4 boundary (the shape the gate calls
the required one, matching the `MAISTRO_MAX_PROJECTS_PER_USER` precedent), and three tests
pin the seam:

| Node | What it holds |
|---|---|
| `test_default_expiry_window_is_read_from_configuration` | a configured deployment observes its configured window — module constant and default `AttributionPolicy` both follow `MAISTRO_REFERRAL_EXPIRY_DAYS` (red-proofed: the test fails when the literal is swapped back) |
| `test_unconfigured_expiry_window_keeps_the_shipped_fallback` | an unconfigured deployment keeps the window #2717 shipped, so the seam cannot silently move behavior for existing tenants |
| `test_malformed_expiry_configuration_fails_loudly` | a non-integer window is a startup failure, never re-guessed into a plausible default — the silent guess is exactly the failure the gate exists to prevent |

No compensating removals: nothing was merged, renamed or dropped. The change
otherwise touches only markdown (`docs/planning/epic-2704-decision-gates.md`) and
removes four epic-side ADR drafts (`43fe6df797`) whose decisions are recorded on
their own D lanes (#2708–#2711), which moves no count.

Why these tests rather than prose: the epic's "no commercial dependencies in graph
runtime" is only a constraint if it fails on a regression, and a keyword scan of the
graph tree fires on 33 existing identifiers in 175 occurrences (`settlement`, `plan`,
`promotion`, `membership` all mean something else there). The two anti-degenerate cases
above exist so the ratchet is neither vacuous nor disable-able — a gate that everyone
switches off is prose with extra steps.
