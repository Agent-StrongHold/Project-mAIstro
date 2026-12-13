# Issue #2828 repair snapshot

- Assigned worktree and branch: auto-2828-2828-needs-you-one-decision-stream-across.
- Starting HEAD verified: 8682e4f31bd9f9d7126fdb297f9586d751ffde06; worktree initially clean.
- Frozen item: #2828, specifically reported exact-debt-ledger/vulture CI failure. No other issues or PRs will be processed.
- Inputs frozen: dispatch-context.json and check-0.log through check-4.log in job fb9627f59b5d40158bc1a4c7a22f63a9.
- Inspect existing decision-stream implementation, adjacent tests, governing ADRs, and actual scanner output before edits. Only reviewed retained identities may be banked under the explicit CI-repair exception.
- Acceptance remains six issue criteria; no claim of UI/runtime completion from earlier attempts is trusted.
- Driver logs inspected: dependency sync, ruff check/format, 37 tests, and core suite inventory passed. These logs do not contain the reported failing exact-debt-ledger run.
- Reproduced canonical vulture gate locally: PASS, 1196 findings / 1196 reviewed identities, unclassified=0, never_allowlist=0, base b51b303cface. No evidence supports a ledger amendment or dead-code deletion at the assigned HEAD. No ledger changes planned.
- Assumption: this is a writer CI-repair round, not permission to invent a worksurface or execution authority. Any unproven criteria will be reported, not cosmetically repaired.
- Architecture evidence: DecisionStreamRegistry is process-local dictionaries/list (decision_stream.py:130-134); FleetComms composes it, while corrective_result only returns a string (layer.py:142). These are not proof of durable cross-surface decisions or next-turn model delivery.
- Documentation lookup ADR-058-workspaces-as-core-product-primitive.md: not found; skipped. Resolve actual filename before reading; no edit based on the missing path.
- CI workflow inspected: exact-debt-ledger comprises provenance, shipped-surface, and vulture checks. All three independently PASS with RATCHET_BASE_REV=b51b303cfaced2402ce528fe1c4ab2a3850e9c94; logs /tmp/2828-{provenance,shipped,vulture}.log.
- Governing ADRs read: ADR-051 (Accepted: existing durable Invocation approval boundary), ADR-081226-69ee (Accepted: canonical Graph/Run/NodeRun/Attempt), ADR-058 (Proposed, not authority). Reconciliation: a process-local fleet registry cannot replace durable HITL/approval settlement; no competing execution/authorization path will be added in this CI-repair.
- First production-reference scan included nonexistent packages/hive-conductor/src; explicitly skipped that path, so it is NOT evidence of absent UI integration. Resolve actual package layout for the final scan.
- Existing tests reviewed: test_rejection_reason_composes_the_corrective_tool_result directly calls FleetComms.corrective_result; it does not invoke a model. test_revision_change_invalidates_an_earlier_approval changes revision by making a second decision, not editing an artifact. Claims of complete AC-2/AC-3 coverage are unsupported.
- Independently executed: ruff check / format PASS; fleet_comms pytest PASS (82 tests); core suite inventory PASS (20854, existing +14 note). No tests added or removed this round.
- Corrected production scan: no fleet_comms/corrective_result/DecisionStreamRegistry references anywhere in packages/hive-conductor. Actual #1049 route is backend/routes/attention.py:34, calling services.attention.list_attention, not FleetComms.attention. HITL settlement uses ApprovalStore.resolve (backend/routes/hitl.py:426), not this registry.
- CLI evidence: run_envelope at cli.py:310 discards _apply return values; main only prints digest. Existing test_cli tests use private _apply for correction/audit echoes, not an actual model turn. Inventory prose needs qualification, not additional test-count debt.
- Executed production acceptance probes (uv run python, subprocess uses python -m maistro.fleet_comms): independent composition roots record approved/rejected for identical asks, both as first decisions; separate CLI processes likewise disagree. CLI stdout is byte-identical with and without corrective_result; no retry-differently text is printed. Fresh FleetComms has no prior audit; event ids restart. Exact-revision lookup denies rev-4 but old rev-3 stays approved until another decision arrives. These reproduce real limitations, not passing acceptance tests. Output: /tmp/2828-acceptance-probes.log.
- Coverage: uv run coverage run --data-file=/tmp/2828-coverage --branch --source=packages/maistro-core/src/maistro -m pytest packages/maistro-core/tests/fleet_comms -x -q PASS; coverage xml PASS; check-diff-coverage.py /tmp/2828-coverage.xml --base b51b303cfaced2402ce528fe1c4ab2a3850e9c94 PASS (90% lines / 80% branch arcs). This is diff coverage only, NOT the publish-set aggregate floor.
- Corrected docs/testing/inventory-notes/2828-decision-stream.md: retain +14 count, qualify registry tests versus product behavior, remove unsupported next-model-turn / end-to-end CLI / #1049-integration claims. No production or ledger changes justified by the reported CI failure.

## Acceptance disposition

| Criterion | Executed evidence | Disposition |
| --- | --- | --- |
| AC-1 two surfaces, one outcome | Existing shared-registry tests pass; independent roots and actual CLI processes accept contradictory outcomes. | NOT PROVEN for production surfaces; process-local only. |
| AC-2 model sees rejection next turn | Existing direct method tests pass; real CLI silently discards corrective_result. No Workspace consumer. | UNVERIFIED next model turn; current CLI cannot provide correction echo. |
| AC-3 artifact edit invalidates approval | Existing test invalidates on a second decision; probe proves exact-revision denial but old record remains approved. | Partial registry evidence; actual artifact-edit path UNVERIFIED. |
| AC-4 every decision audits | Existing event tests pass; probe proves fresh root loses history. | Process-local only; durable audit/replay UNVERIFIED. |
| AC-5 keyboard/screen-reader worksurface | Existing a11y spec filenames identified, none connected to this stream; no walkthrough supplied. | UNVERIFIED. |
| AC-6 extends #1049, no second inbox | Existing tests only compose FleetComms ledger; real #1049 route projects services.attention, with no fleet import anywhere in hive-conductor. | NOT PROVEN; fleet ledger is separate from Workspace Attention. |

## Reproduction of key counterexamples

Use `uv run python` with:

```python
from maistro.fleet_comms.layer import FleetComms

ask = dict(
    lane="chat",
    kind="tool-permission",
    subject="shell.exec",
    revision="rev-3",
    at="2026-12-12T09:00:00",
)
a, b = FleetComms(), FleetComms()
first = a.decide(**ask, outcome="approved", reason="read only")
second = b.decide(**ask, outcome="rejected", reason="unreviewed command")
assert first.record.outcome != second.record.outcome
assert not second.already_decided
assert FleetComms().decision_audit() == ()
```

For the real CLI, send JSON `{day: "2026-12-12", commands: [...]}` via stdin
to `uv run python -m maistro.fleet_comms`. Use the ask fields above plus
`op: "decide", outcome: "rejected", reason: "unreviewed command"`.
Append `{op: "corrective_result", kind: "tool-permission", subject:
"shell.exec", revision: "rev-3"}` and compare stdout: identical, no correction
instruction. A separate invocation deciding approved also succeeds as a new decision.

## Handoff

- Verdict: NEEDS-REPAIR for actual product acceptance; reported exact-debt-ledger failure is not reproducible at assigned HEAD.
- Do not repeat another ledger-only repair round on this same HEAD: all exact-debt-ledger steps already pass.
- Next work should extend the existing durable ApprovalStore/HITL authority with revision/reason metadata and project its records into services.attention, not promote a parallel registry into another authority. Then assert actual model-input delivery and keyboard/screen-reader deciding against the same durable row.
- No new scheduler, Goal store, decision authority, authorization bypass, grants, or GitHub mutations introduced. No test-count changes. No owner walkthrough, merged acceptance commits, whole publish-set coverage run, or browser/a11y run claimed.
- Final docs validation initially found `unformatted: File would be reformatted` at REPAIR-2828-NOTES.md:42:1 (Python fenced snippet). Applied the exact suggested formatting; final ruff check / format (7954 files) and git diff --check all PASS. Final core inventory also PASS (20854).
- Progress: {checked: 1, done: 0, skipped: 0, errors: 0, next: "production decision/HITL/Attention integration and worksurface evidence"}. Focused CI validation completed; issue acceptance unresolved.
