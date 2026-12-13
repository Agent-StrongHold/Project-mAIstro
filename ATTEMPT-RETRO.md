## What I tried
- Verified assigned HEAD 8682e4f31bd9 and initially clean worktree; froze #2828 and the supplied base b51b303cfa. Read AGENTS.md, relevant ADRs, dispatch evidence, prior result, and all five driver check logs.
- Read decision_stream.py, layer.py, cli.py, adjacent tests, and the actual Workspace Attention/HITL routes. Preserved canonical Graph/Run/NodeRun/Attempt and existing ApprovalStore authority.
- Ran all exact-debt-ledger steps with RATCHET_BASE_REV=b51b303cfaced2402ce528fe1c4ab2a3850e9c94: check-ratchet-provenance.py, check-shipped-surface-truth.py, and check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'.
- Ran uv run ruff check .; uv run ruff format --check .; uv run pytest packages/maistro-core/tests/fleet_comms -x -q; core suite inventory; branch coverage and diff-coverage against the supplied base.
- Executed independent-root and real CLI subprocess probes. Corrected docs/testing/inventory-notes/2828-decision-stream.md acceptance overclaims, keeping its +14 count. Added REPAIR-2828-NOTES.md with evidence, reproduction, and handoff.

## What worked
- All three exact-debt-ledger checks pass: 1196 findings / 1196 reviewed identities, unclassified=0, never_allowlist=0. No evidence justified a ledger amendment or dead-code deletion.
- Fleet tests: 82 passed; inventory: 20854 core identities, no count change. Ruff check/format pass. Diff coverage passes 90% lines / 80% arcs; whole publish-set coverage is not claimed.
- Real subprocess probes exposed acceptance gaps hidden by passing private-handler tests. Logs: /tmp/2828-{acceptance-probes,pytest,inventory,provenance,shipped,vulture,diff-coverage}.log; durable summary/reproduction in REPAIR-2828-NOTES.md.
- Resolved actual Workspace package layout (backend/frontend) rather than repeating prior claims that no UI exists.

## What didn't
- Reported exact-debt-ledger failure does not reproduce at assigned HEAD. No speculative gate, ledger, or production edits made.
- Probe symptom: "AC-1 counterexample: independent FleetComms roots accept opposite outcomes for the same ask: approved rejected". Process-local dictionaries do not provide shared durable decisions.
- Probe symptom: "AC-2 counterexample: real CLI output identical with/without corrective_result; correction echo is discarded". cli.py:316 ignores _apply returns; no model turn consumes the string.
- Audit disappears in a fresh root; revision invalidation only runs when another decision arrives, not on artifact edit. AC-3 lifecycle and AC-4 durable replay remain unverified.
- #1049 routes/attention.py uses services.attention, not FleetComms.attention. AC-6 integration and AC-5 keyboard/screen-reader deciding remain unproven; no walkthrough supplied.
- Final docs check initially failed: "unformatted: File would be reformatted" at REPAIR-2828-NOTES.md:42:1 (Python fenced snippet). Applied the suggested formatting before final validation.
- Initial documentation lookup failed: "ENOENT: no such file or directory" for ADR-058-workspaces-as-core-product-primitive.md; skipped and read the resolved ADR-058-a2a-delegation-protocol.md. Initial scan included nonexistent hive-conductor/src; corrected to the real package before conclusions.

## What might work next
- Stop redispatching a ledger-only fix on this HEAD; use the passing exact-debt-ledger evidence. Acceptance verdict remains NEEDS-REPAIR, not integration approval.
- Extend the existing durable ApprovalStore/HITL authority with reason/revision metadata and project those same rows into Workspace Attention. Do not create a parallel durable DecisionStreamRegistry authority.
- Test two independently composed surfaces resolving one durable row, artifact changes before another decision, audit replay after restart, and the actual next model-input messages carrying the rejection verbatim.
- Add a keyboard/screen-reader worksurface scenario against that same row and obtain an owner walkthrough; keep inventory deltas accurate. No GitHub mutation or push performed.
