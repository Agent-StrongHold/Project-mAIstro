# #2810 bounded repair — ad4664c17caa49ba9716dbd9c53d8a44

## Frozen scope
Only issue #2810; starting HEAD 8f7e716d036b37c664c26c5e193bafde685f3c94; assigned develop base f4c7176c885e4616b48b2464cd3add6c78573ff3. Inspect existing live-voice production paths, adjacent tests and ADR; run named vulture gate and focused validation. No new product scope or provider enrollment.

## Incoming state / assumption
Worktree arrived mid-merge with MERGE_HEAD exactly equal to assigned develop base. Only unmerged file: ATTEMPT-RETRO.md; remaining staged files are incoming #2828 work from that base, not a new lane assignment. Complete this existing develop merge without changing its product content. Preserve prior retros in history and external salvage artifacts, then replace the conflicted root retro with this attempt's required four sections.

Backups made before edits: ../incoming-2810.patch, ../incoming-2810-index.patch, ../incoming-2810-ATTEMPT-RETRO.md. No reset, restore, clean, abort or content deletion performed.

## Driver evidence inspected
check-0.log: dependency check passes; check-1.log ruff passes; check-2.log 7975 formatted; check-3.log 66 targeted tests pass; check-4.log backend inventory 5590 matches. These are driver results, not independent reruns.

## Acceptance snapshot
AC1 requires real registered provider and owner walkthrough; AC2 paired device/browser task reports; AC3 wire-level privacy plus failure cases; AC4 decision record and owner-reviewed recommendation. Local mocks cannot graduate these requirements. Independent validation: exact requested vulture command passes (1196 reviewed / 1196 findings, unclassified 0); ruff check and format --check pass; targeted test_voice_live_sessions.py + test_security_headers.py: 45 passed. No vulture ledger amendment justified. ADR-121226-9f2e explicitly records missing real-provider, paired reports, privacy and owner ratification evidence. Transport speech_started now calls interrupt() (prior dispatch claim of no call is stale).

Additional independent checks pass: check-security-inventory.py (26 rows, 67 paths), check_enumerations.py (no new gaps), check-frontend-typed-client.py (none new), tests/test_http_client_sites.py + tests/test_shipped_surface_truth.py (49 passed), scoped backend suite inventory (5590 match). Vulture initially reported base c20534687245 before merge completion. Post-merge rerun at 3bf67e76c830 reports assigned base f4c7176c885e and passes again: 1196/1196, unclassified 0. No test additions and no ledger changes by this worker.

## Outcome
Resolve the preserved develop sync and commit validation notes only; do not manufacture provider/owner evidence or change disabled-by-default availability. AC1 real-provider demonstration UNVERIFIED; AC2 paired reports UNVERIFIED (instrumentation tests pass); AC3 real-browser privacy UNVERIFIED (server tests pass); AC4 owner review UNVERIFIED (Proposed ADR exists). Hosted Gate C for resulting SHA UNVERIFIED. Checked 1, done 0 graduation items, skipped 0, errors 0 executable checks; next: owner-run evidence and hosted validation.
