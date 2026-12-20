## What I tried
- Froze #2866 at 77099433db58; backed up seven incoming modified files to ../incoming-2866.patch before edits. No remote calls, ref changes, subagents or GitHub mutations.
- Read instructions, captured issue body, prior audit, accepted ADR-081226-69ee/9944 and ADR-120326-b51e, importer/routes, State/JsonStore persistence and adjacent tests.
- Salvaged the paired composition/provenance transaction, template-first retry path and typed HTTP failures. Corrected claims: template filing is separate and timeouts have unknown outcomes.
- Consolidated core put_raw onto its batch primitive; added authenticated SQLite-fault/retry HTTP proof to inherited tests. Added +8 backend/+5 core inventory note and REPAIR-2866-NOTES.md acceptance matrix.
- Ran targeted backend/core tests, root ruff checks, suite/API/permissions/durable/vulture/stale/provenance gates and an in-process regression-strength probe.

## What worked
- Final backend battery: 282 passed; complete core tests/state suite: 125 passed. Commands and package paths are recorded in REPAIR-2866-NOTES.md.
- SQLite triggers abort the second statement after the layout write: both composition and record roll back. HTTP failure preserves the full prior layout; retry uses template v1 and exports canonical bytes.
- Replacing batch with independent writes in a temporary pytest plugin makes the rollback test fail: revision 1 leaks. No source changes for this probe.
- Root ruff check/format and diff check pass. Inventory: 21 suites match, 43569 unique identities. API: 411 handlers, zero canned; permissions: 43 declared.
- Vulture final 1256 -> 1256; 143 durable tables; stale-baseline/provenance checks pass. No ledger/grant edits.

## What didn't
- No driver check-*.log files supplied; none adopted.
- Initial HTTP test assumed region order: "AssertionError: assert 'studio.board' == 'user.own'". Locate by stable ID instead.
- Successful import changes pinned geometry: "{'position': 1} != {'position': 0}". UNRESOLVED; rollback preserves the whole prior layout, but successful installation does not prove pin-position stability.
- Vulture initially: "unused method 'put_raw_many' (60% confidence)"; backend-only call is outside its scan. Single-row core writes now share the same batch implementation instead of duplicating SQL.
- Core consolidation initially: "AttributeError: '_CommitFailingConnection' object has no attribute 'executemany'". Use execute per row within ONE transaction; adjacent commit-failure tests now pass unchanged.
- Full install atomicity remains incomplete: a later fault leaves an unreferenced template; successful re-import increments revision. SQLite reopening is not a full process restart.
- BookMaker still refuses missing "canvas.studio". YAML/snapshot/preview/assets, two PG nodes/different Bindings, provider/asset denial, real Canvas/HITL/PDF and visual/consent proof remain UNVERIFIED.

## What might work next
- Integrate canonical template installation with the durable import boundary; prove late failures and unknown acknowledgments without a competing authority or ad-hoc compensation.
- Resolve successful-import pin geometry/revision stability, then implement canonical YAML/JSON normalization, preview and authorized snapshot portability.
- Obtain owning module/shell/PDF implementations and run two clean PG-backed nodes through real BookMaker approvals/PDF/export/re-import, denials and restart scenarios.
- Checked 1 issue, delivered 1 bounded partial repair, completed 0 full issues, skipped 0. Verdict NEEDS-REPAIR; do not repeat unchanged verification as a substitute for remaining implementation.
