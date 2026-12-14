## What I tried
- Froze scope to #2864, head a2ff4f107368, base 09ad85d61ee5; verified clean starting tree and read driver check-0..4 logs plus dispatch context.
- Inspected commerce types, services, provider, widgets, CLI tests, inventory note, relevant commercial ownership and Capability/Provider/Binding/Invocation ADRs.
- Ran CI-exact provenance, shipped-surface and Vulture gates with RATCHET_BASE_REV=09ad85d61ee53730151f1b757bcb3cb027c3f643; ran lifecycle gate, ruff check/format, commerce pytest and scoped inventory.
- Added REPAIR-2864-ROUND-NOTES.md; replaced this retrospective (earlier content retained in git history). No implementation, tests, ledgers or grants changed: reproduced evidence did not justify a Vulture repair.

## What worked
- exact-debt-ledger does not reproduce: provenance and shipped-surface pass; Vulture reports 1190 findings, 0 unclassified, commerce-unused-function: 0.
- Ruff check and format pass; commerce pytest reports 128 passed; scoped suite inventory reports 128 unique tests and matches the existing +128 note.
- Local PDF preflight and honest remote-URL refusal have reachable production code and passing tests; non-book custom-format shell flow passes with a stubbed provider.

## What didn't
- Lifecycle gate exits 1: "commerce.types::OrderStatus: NEW work-state vocabulary is absent from the trusted base and has no already-landed authorization". scripts/check-execution-lifecycles.py:787 reads base authorizations; candidate banking cannot authorize itself.
- Server-side governed widget authorization remains unimplemented: widgets/registry.py:54,62 declares permissions only; widgets/order_table.py:97 selects action metadata by status; service mutations have workspace scope but no principal/policy check.
- Live finalized BookMaker -> sandbox order DoD remains UNVERIFIED: CLI tests use generated PDFs and a stub Lulu client, not actual exports and live sandbox credentials. Hosted CI is also UNVERIFIED.

## What might work next
- Authorized owner lands the OrderStatus lifecycle grant separately on trusted develop, then reruns the gate on a synced branch; do not self-authorize or rename domain states to evade it.
- Implement widget actions via the existing canonical governed Binding/Invocation seam with allow/deny tests; do not introduce a parallel authority.
- Supply finalized BookMaker PDFs and secure sandbox access, prove secret-backed shell composition and live acceptance, then rerun hosted checks.
- Progress: checked 1, done 1 bounded validation, skipped 0, errors 1 lifecycle blocker; see REPAIR-2864-ROUND-NOTES.md for acceptance limits.
