---
inventory-delta:
  packages/maistro-rsi/tests: +24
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

## Tests added (+24 node IDs)

- `packages/maistro-rsi/tests/test_pack_proposal.py` (+22, new):
  - `TestNoRawModelHttpOrBuildersLoop` (3): zero raw model HTTP call sites across `maistro-rsi`; `pack_proposal.py` never imports `maistro_bootstrap.builders`; invalid candidate pack manifests fail closed at creation.
  - `TestPromotionContractAndEvalRefusals` (6): refusal without activation contract file; refusal on expired/wrong-token contract file; refusal without matching eval (missing + stale/diff-mismatched); refusal on self-approval and fusion-judge rejection; happy-path tier promotion via canonical `EvalSummary` + `PromotionLedger`; schema parity against `services/rsi_activation.py`.
  - `TestMidRunCrashRecovery` (5): mid-run kill during staging leaves target intact and recovers idempotently; corrupted-target restore + partial-new-target cleanup via `maistro-rsi recover-proposals` CLI (with and without `--audit-log`); default non-`--json` CLI output renders the recovery shape (regression: `_print_summary` reuse crashed with `KeyError: 'run_id'`); unpromoted proposal cannot be applied; full atomic apply commits candidate bytes and cleans staging.
  - `TestTelemetryRefineryAndAuditTrail` (2): end-to-end `telemetry -> proposal -> eval -> decision` durable JSONL audit chain verification (plus tamper detection); empty/unmeasured telemetry metrics stay `None`.
  - `TestCharteredUnattendedPrincipal` (1): absent, incomplete, valid (excluding activate/promote grants), and deny-wins charter resolution over canonical `ProjectScopeStore`.
  - `TestDeferredRsiRoadmapDecisionUnchanged` (1): `rsi_activation_contract_file` default remains `""` (disabled).
  - `TestFailClosedEdgeCases` (4): unreadable/malformed/non-object/bad-timestamp activation contracts; invalid proposal inputs and mismatched `pack_id`; validation refusal matrix; unresolvable charter and incomplete audit chain detection.
- `packages/maistro-rsi/tests/test_free_router.py` (+1): `test_resolve_degrades_on_provider_error_and_works_inside_running_loop`.
- `packages/maistro-rsi/tests/test_gateway.py` (+1): `test_reasoning_token_split_and_starvation_branches`.
