---
inventory-delta:
  packages/maistro-rsi/tests: +47
---

# 2830: RSI rework — candidate pack proposals, governed egress, and crash-safe recovery

Implements issue #2830 (`[M3-E][Factory] RSI rework: a proposal is a candidate pack, promoted through the same gate as everything else`).

## Production changes

- `packages/maistro-rsi/src/maistro_rsi/gateway.py` — migrated `make_gateway_llm_call` from raw `client.post(.../v1/chat/completions)` onto the approved Provider seam (`maistro.capabilities.providers.llm_gateway.execute_model_chat`).
- `packages/maistro-rsi/src/maistro_rsi/free_router.py` — migrated `resolve_concrete_free_model` from raw `_post(_OPENROUTER_DIRECT)` onto `execute_model_chat` (`base_url_is_api_base=True`).
- `packages/maistro-rsi/src/maistro_rsi/autorun.py` — migrated both raw model HTTP sites (`make_llm_lineage_reviewer._review` and `make_llm_proposer._propose`) onto `execute_model_chat` and removed the raw `_post` helper.
- `quality/model-egress.json` & `quality/direct-effect-call-sites.json` — pruned the three migrated `maistro_rsi` callers (`maistro_rsi.autorun`, `maistro_rsi.free_router`, `maistro_rsi.gateway`) as required by the two-way egress ratchets (`16 -> 13` callers, `0` remaining in `maistro-rsi`).
- `packages/maistro-rsi/src/maistro_rsi/pack_proposal.py` (new) — pack-driven RSI proposals (`PackProposal`, `produce_pack_proposal`, validated via `maistro.extensions.packs.inspect_pack_manifest`, never importing `maistro_bootstrap.builders`); canonical `Invocation` telemetry refinery (`analyze_invocation_telemetry`, `propose_from_telemetry`, unmeasured metrics stay `None`); validation gate composing `ProposalEvalEvidence`/`EvalSummary`, `SandboxedTestEvidence`, Warden `quarantine_scan`, and optional `FusionJudge`; tier promotion gated by the operator-recorded activation contract file + matching passing eval + shared M4 `PromotionContract` (`promote_pack_proposal`, nothing self-activates); crash-safe write-ahead journal and idempotent recovery (`PackProposalTransaction`, `recover_interrupted_proposals`); chartered unattended principal (`svc-rsi-refinery`, `resolve_rsi_refinery_charter`); append-only JSONL audit trail (`ProposalAuditTrail`, `verify_audit_chain`).
- `packages/maistro-rsi/src/maistro_rsi/__init__.py` & `cli.py` — exported the pack-proposal contract and wired the `maistro-rsi recover-proposals` CLI subcommand (with a recovery-shaped `_print_recovery_report`; the RSI-cycle `_print_summary` printer crashed the human-readable path with `KeyError: 'run_id'` and is now used only by the cycle command).
- `packages/maistro-rsi/src/maistro_rsi/pack_proposal.py` (salvage round hardening on the same file) — fail-closed diff fidelity: `_verify_diff_describes_candidate` (via `_iter_diff_body`/`_parse_unified_diff_hunks`/`_apply_hunks_to_lines`) refuses a proposal whose `diff` does not reproduce the candidate manifest from the base (guards against an empty/stale/unrelated diff masking candidate content from the Warden scan); `_compute_cost_per_decision` keeps numerator and denominator on the same measured population (a run without cost telemetry makes the metric unknown instead of a diluted average); `PackProposalTransaction.apply` binds the promotion record to the exact proposed bytes (content_hash + `pack:<pack_id>:<tier>` subject) under a per-target `fcntl.flock`, refuses stale targets whose live bytes diverge from the proposal's base digest (`StaleTargetError`), so concurrent/replayed decisions cannot clobber newer pack bytes.

## Tests added (+32 node IDs)

- `packages/maistro-rsi/tests/test_pack_proposal.py` (+22, new):
  - `TestNoRawModelHttpOrBuildersLoop` (5): zero raw model HTTP call sites across `maistro-rsi`; `pack_proposal.py` never imports `maistro_bootstrap.builders`; invalid candidate pack manifests fail closed at creation; a stale/unrelated diff (one that does not reproduce the candidate manifest from the base) is rejected at creation, while a matching diff is accepted and identical manifests need no diff.
  - `TestApplyBindsDecisionToCandidateBytes` (2): a reused caller-supplied `proposal_id` cannot replay a promotion decision onto different candidate bytes (PermissionError, target untouched); a promotion record approved for a different pack/tier subject is refused.
  - `TestPromotionContractAndEvalRefusals` (6): refusal without activation contract file; refusal on expired/wrong-token contract file; refusal without matching eval (missing + stale/diff-mismatched); refusal on self-approval and fusion-judge rejection; happy-path tier promotion via canonical `EvalSummary` + `PromotionLedger`; schema parity against `services/rsi_activation.py`.
  - `TestMidRunCrashRecovery` (6): mid-run kill during staging leaves target intact and recovers idempotently; corrupted-target restore + partial-new-target cleanup via `maistro-rsi recover-proposals` CLI (with and without `--audit-log`); default non-`--json` CLI output renders the recovery shape (regression: `_print_summary` reuse crashed with `KeyError: 'run_id'`); unpromoted proposal cannot be applied; CLI dispatcher fails closed on an unhandled parsed command (`parser.error`, SystemExit 2); full atomic apply commits candidate bytes and cleans staging.
  - `TestTelemetryRefineryAndAuditTrail` (3): end-to-end `telemetry -> proposal -> eval -> decision` durable JSONL audit chain verification (plus tamper detection); empty/unmeasured telemetry metrics stay `None`; partial cost coverage (one run lacking cost telemetry) reports unknown rather than a diluted per-decision average.
  - `TestCharteredUnattendedPrincipal` (1): absent, incomplete, valid (excluding activate/promote grants), and deny-wins charter resolution over canonical `ProjectScopeStore`.
  - `TestDeferredRsiRoadmapDecisionUnchanged` (1): `rsi_activation_contract_file` default remains `""` (disabled).
  - `TestFailClosedEdgeCases` (4): unreadable/malformed/non-object/bad-timestamp activation contracts; invalid proposal inputs and mismatched `pack_id`; validation refusal matrix; unresolvable charter and incomplete audit chain detection.
  - `TestStaleTargetGuard` (2): a live target diverging from the proposal's base digest is refused and left untouched; two concurrent applies serialize per target (first wins, second hits the stale guard).
- `packages/maistro-rsi/tests/test_free_router.py` (+1): `test_resolve_degrades_on_provider_error_and_works_inside_running_loop`.
- `packages/maistro-rsi/tests/test_gateway.py` (+1): `test_reasoning_token_split_and_starvation_branches`.

## Codex review repair round at f3b4e8fcb3 (+15 node IDs, delta 32 -> 47)

Addresses the two Codex P1 findings still open on `pack_proposal.py`: `:749` (unified
 diffs rejected on newline-terminated manifests) and `:1615` (recovery of an
interrupted proposal overwrote a later transaction's committed bytes).

- `_diff_between` (test helper) now emits the `git diff` shape faithfully, including
  `\ No newline at end of file` markers, so fixtures match the canonical producer.
- `TestNoRawModelHttpOrBuildersLoop` (+11): `test_pretty_printed_manifest_diff_preserves_line_endings`
  (end-to-end through `produce_pack_proposal`, asserts the applied diff reproduced the exact
  candidate bytes); `test_apply_unified_diff_round_trips_line_endings` (7 params: git marker on both
  sides, candidate losing/gaining a final newline, CRLF manifest, multi-hunk, `@@ -0,0`
  insertion before the first line); `test_bare_final_diff_line_inherits_base_ending` (3 params:
  `lineterm=""` diffs whose final line carries no terminator inherit the base's ending).
  All 11 fail on the pre-repair applier with `ValueError: diff context does not match base manifest`.
- `TestRecoveryDoesNotClobberNewerCommits` (+4): A interrupted during staging, B applied on the
  same base, recovery of A leaves B's bytes intact and reports `skipped_foreign_targets` with a
  `recovery_skipped` audit record (A retried on the next pass); a commit that landed before the
  kill is rolled back so journal/audit/target agree; chained interruptions undo newest-first to the
  true pre-apply state; an interrupted first install does not delete a target another transaction
  committed. All 4 fail on the pre-repair recovery (B's bytes overwritten / field absent).
