## What I tried
- Frozen scope: issue #2724, supplied dispatch context, exact starting HEAD 6edc5d25be, and already-in-progress merge of supplied base 78980f73d2. No remote enumeration or mutations.
- Found an inherited merge conflict only in this retrospective; incoming #2826 code/tests are preserved unchanged, not a new implementation for #2724.
- Preserved initial diff at /home/dev/Git/wt/incoming-2724-49c7.patch; original retrospective versions remain in Git index/history until merge completion.
- Ran bounded local validation instead of repeating prior no-artifact cycles; recorded commands and AC limits in docs/testing/issue-2724-current-attempt.md.
- Read accepted ADR-083026-6c72 and proposed ADR-120826-b7f4; inspected startup composition and canonical forwarding tests. No authority changes, new tests, or ledger edits.

## What worked
- HEAD and MERGE_HEAD resolve to the exact supplied candidate and base. All incoming implementation changes are already staged; no production conflict exists.
- Fresh `uv run ruff check .` and `uv run ruff format --check .` pass (8090 files); CI-exact vulture scan passes (1196 reviewed = 1196 findings, zero unclassified). No ledger amendment warranted.
- Certification/vector/canonical-forwarding/core-HITL selection: 279 passed, 1 xfailed; product HITL: 90 passed. Incoming merge smoke: 80 passed, 2 skipped.
- Inventory passes: 21 suites, 41560 unique IDs; execution-lifecycles passes 19/19; reachability passes (1624 modules, 75 unreachable). Existing incoming inventory notes retained.

## What didn't
- Initial status: "UU ATTEMPT-RETRO.md". Resolved this documentation-only conflict while preserving the incoming implementation unchanged.
- Fresh `uv run python scripts/check-external-interaction-certification.py --gate` exits 1: "admissible=True, certified=False". Ledger still has exit_ready=false, candidate_sha=null, claims={}; source preflight is not deployed certification.
- Dispatch parser initially raised "AttributeError: 'list' object has no attribute 'get'"; corrected list parsing shows 83 checks: 25 success, 1 skipped, 54 queued, 3 in progress. Not completed green CI.
- No check-*.log in supplied job directory. Real-PG/provider/deployed signing UAT not rerun or claimed; AC1/AC2 whole-path and AC4/DOD remain UNVERIFIED.
- `git diff --cached --check` exits 2: "2826-validation.md:71: new blank line at EOF." This is preserved incoming documentation, not a guessed code defect; commit initially did not execute after the chained check.

## What might work next
- Release owner must supply completed green hosted CI at an exact candidate and deployed email → Entra AND Google → scoped UI → policy-required exact-effect signing → canonical continuation UAT (positive/negative).
- Then rerun required real-PG legs and strict certification with truthful claims. Do not repeat local-only scans without new evidence or a reproduced defect.
- Commit the preserved base merge plus this handoff; checked=1, done=1 bounded assessment, skipped=0 issues, unexpected validation errors=0. Certification remains BLOCKED.
