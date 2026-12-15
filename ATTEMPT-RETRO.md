## What I tried
- Processed only #2864 at assigned clean head b2c3a95f7707; read dispatch snapshot and check-0..4.log without refreshing GitHub.
- Read accepted ADR-032, ADR-081226-a66b, ADR-081226-6b46; inspected commerce service/provider/widget code, adjacent tests, inventory and CI workflow.
- Ran all three exact-debt-ledger commands with CI argv and RATCHET_BASE_REV=b186f8b8f5846073278919dffdf5c220fbb86a3e, plus execution-lifecycle and merge-marker gates.
- Ran root Ruff lint/format, commerce pytest and scoped inventory; independently probed secret-only public submission.
- Added REPAIR-2864-JOB-0dc85df5.md and replaced this inherited conflicted retrospective; original text remains in starting-head history. No production, test or ledger edits.

## What worked
- Exact-debt steps PASS: provenance 60 consumers, shipped-surface truth complete, Vulture 1190 findings / 0 unclassified / commerce-unused-function 0. No ledger amendment justified.
- Ruff lint and format PASS; commerce suite 128 passed; inventory confirms 128 unique tests, zero duplicates, matching existing +128 note.
- Preflight refusal and local custom-format shell tests pass; they exercise production services with fake HTTP, not the live sandbox.
- Named retrospective conflict-marker failure repaired by writing this required current report; no authority or gates bypassed.

## What didn't
- Lifecycle gate exits 1: `commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization`.
- Initial merge-marker gate exits 1: `FAIL: conflict markers in tracked files` (ATTEMPT-RETRO.md).
- First probe construction failed: `TypeError: ShippingAddress.__init__() missing 2 required positional arguments: 'name' and 'street1'`; corrected with valid address.
- Corrected public service probe refuses before secret resolution: `[FULFILLMENT_PROVIDER_NOT_CONFIGURED] Fulfillment provider lulu not configured`; backend calls=0.
- Widget tests prove metadata only; governed server-side action execution and actual BookMaker-to-Lulu sandbox DoD remain UNVERIFIED.

## What might work next
- Authorized policy owner independently lands lifecycle approval on trusted develop; rerun unchanged gate against the resulting integration base.
- Repair lazy credential admission through the existing provider/service seam; add public secret-only allow/refusal regression tests with inventory delta.
- Wire widget actions through canonical authorized Binding/Invocation and prove allow/deny behavior, without a second authorization path.
- Validate finalized BookMaker exports through the actual shell to an approved live Lulu sandbox; do not label stub HTTP evidence as live acceptance.
