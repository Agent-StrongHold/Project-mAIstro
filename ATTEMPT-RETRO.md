## What I tried
- Preserved incoming unfinished merge in ../incoming-2810.patch and ../incoming-2810-index.patch; froze scope in repair-2810-handoff.md.
- Read repository instructions, supplied dispatch/check logs, proposed audio ADR and accepted containment/idempotence ADRs.
- Resolved ADR-INDEX.md with both entries, regenerated frontend types.gen.ts from OpenAPI, and re-derived reachability/provenance conflicts with capture-baseline-provenance.py.
- Ran production frontend build, ruff check/format, focused backend pytest, transport node tests, security/enumeration/typed-client/ADR/provenance gates and required vulture scan.
- Preserved all pre-existing staged develop changes; no provider calls, ledger grants, GitHub mutations or shared-stack teardown.

## What worked
- OpenAPI dump (346 paths, 217 schemas), client generation and frontend build passed.
- Fresh build removed stale data-font artifact; test_csp.py + test_voice_live_sessions.py: 68 passed; voice-live-transport.test.mjs: 7 passed.
- Ruff check and format passed (5087 files); security inventory, enumerations, typed client, ADR index and provenance verify passed.
- All five incoming conflicts resolved in merge commit 4ce99a101741; generated data re-derived rather than hand-pinned.
- Post-merge CI-exact vulture passed: base 085731846706, 1256 reviewed = 1256 findings; no ledger amendment needed.
- Reachability passed (1695/78); HTTP-client/shipped-surface pytest: 52 passed; suite inventory: 5849/zero duplicates; stale-baseline gate: 3 artifacts passed.

## What didn't
- Supplied check-3.log: "AssertionError: assert ['index-BJpAb62y.css'] == []"; stale build, resolved by rebuilding, no source patch needed.
- Pre-commit vulture scan: "New Vulture debt is not authorized by the trusted base." Comparison used b186f8b8 before merge completion; resolved after merge, no scanner debt added.
- Initial stale-baseline invocation: "error: the following arguments are required: --inventory"; corrected CI-exact invocation passed.
- ADR-121226-9f2e:116-119: "Real-provider walkthrough still required", "Paired device/browser scenario reports not yet collected", "Real-browser audio-privacy verification still required", "Owner ratification outstanding".
- Gate C needs clean disposable daemon; current docker ps has maistro-engine/postgres/litellm/hive-conductor. Its teardown would affect shared services; not run.

## What might work next
- Owner must resolve native-duplex versus canonical-text read-back semantics and review ADR; keep Live opt-in.
- Consented owner/user should execute AC1 walkthrough, AC2 paired scenarios and AC3 real-browser privacy tests against registered provider with approved budget.
- Run canonical Gate C on disposable CI runner at final commit; in_progress is not failure evidence.
- See repair-2810-handoff.md for final gate results and acceptance gaps; no graduation approval claimed.
