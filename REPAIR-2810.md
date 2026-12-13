# Issue #2810 — repair snapshot

Scope frozen: issue #2810, assigned HEAD f3717ad76adb141c2d98a6b9a59e3eb0d2d830a1, supplied develop base c2053468724546f43a5488556ae0bb4ea11d3267; supplied dispatch-context.json and check-0..4.log only. No GitHub mutations or re-enumeration.

Initial state: pending merge of exactly the supplied develop base, with only ATTEMPT-RETRO.md unmerged. Incoming #2824 changes are develop content, not a new assignment. Preserve all staged content; resolve only the retrospective. Backups: ../incoming-2810.patch, ../incoming-2810-index.patch, ../incoming-2810-retro-conflict.md. Historical retrospective versions remain in both merge parents and the conflict backup.

Driver evidence inspected: check-0 sync succeeds; check-1 ruff passes; check-2 format passes (7967 files); check-3 66 voice/CSP tests pass; check-4 backend suite inventory matches 5590. These do not demonstrate a real-provider browser walkthrough or owner approval.

Acceptance from the frozen issue: AC1 real native provider/two turns/barge-in/text roundtrip/authorized artifacts; AC2 paired device/browser measurements and failures; AC3 no outgoing data after mute/end, restart/leak prevention and adverse scenarios; AC4 comparative owner-reviewed graduation decision before default availability. Focused validation executed: `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -x -q` → 66 passed. CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → RC=0, 1196 findings/1196 reviewed identities, unclassified=0. No ledger amendment justified. Pre-merge ratchets report the merge base d1564fe1e275 even with RATCHET_BASE_REV set to the supplied develop SHA; repeat after completing the pending merge.

Other executed gates: check-ratchet-provenance.py (56 consumers), check-shipped-surface-truth.py, check-security-inventory.py, check_enumerations.py (one existing gap, none new), check-frontend-typed-client.py (14 raw fetch/67 hand-typed, none new) all passed. No gate or ledger edits.

Read Proposed ADR-121226-9f2e and Accepted ADR-083026-5fab. Reconciliation remains: credential/lifecycle broker only; finalized transcripts enter canonical chat admission, no alternate scheduler or authorization path. The proposed ADR evidence table explicitly leaves all four graduation criteria incomplete. No real-provider credentials, browser privacy recording, paired scenario report, or owner ratification was produced this round. AC1–AC4 remain UNVERIFIED as full criteria despite passing doubles.

Source-review risk: VoiceLiveControls.tsx finalized-turn callback (dispatchNextTurn) does not capture/check startEpochRef before using the current transportRef for read-back or postEvent for completion. A completion from an ended session could target a newly latched session after scope change. Not dynamically reproduced this round; AC3 late-completion isolation must not be claimed. No speculative code repair made in a vulture-gate round.

No tests added, so no inventory delta needed. Existing notes retained. Incoming develop changes and inventory note preserved unchanged.

Merge committed as cc7a7edee0; supplied base is now an ancestor. Post-merge first-hand checks: `uv run ruff check .` passes; `uv run ruff format --check .` passes (7968 files); exact vulture scan passes against c20534687245 (1196/1196); provenance passes against c20534687245 (56 consumers); `uv run pytest tests/test_http_client_sites.py tests/test_shipped_surface_truth.py -x -q` → 49 passed; `git diff --check` clean. No fresh clean-install/Gate C or acceptance-state run, frontend browser run, or live-provider run claimed.

Disposition: NEEDS-DEEP-REVIEW, not graduation approval. Checked: 1 issue; completed: develop-merge salvage and focused validation; skipped: live-provider/owner evidence; errors: no reproduced scanner failure. Next: owner walkthrough and focused late-completion isolation verification. Writer-authored files this round: ATTEMPT-RETRO.md, REPAIR-2810.md; other merge changes are untouched incoming develop content.
