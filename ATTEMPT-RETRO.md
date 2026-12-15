# ATTEMPT-RETRO — L2810 verifier/writer round at 8075c4aee1

## What I tried
- Read driver check-0..4.log (all RC=0): uv sync, ruff check, ruff format, pytest test_csp+test_voice_live_sessions (66 passed), suite inventory 5607 ok/0 dup.
- Re-ran CI-exact gates: vulture (1195=1195, 0 unclassified), check_enumerations (0 new), check-security-inventory (OK), check-frontend-typed-client (0 new), pytest tests/test_http_client_sites.py tests/test_shipped_surface_truth.py (52 passed), node --test voice-live-transport.test.mjs (7 passed), check-reachability (1632/75), check-stale-baselines (ok 3), capture-baseline-provenance --mode verify (verified).
- Ran check-ac-state.py --run-tests --ratchet at HEAD and at base b186f8b8 (git archive to /tmp/base2810): both reproduce design_coverage 41.5529 < floor 46.1598, FAIL.
- Verified prior findings in code: voice_live.py:186 shared_client (#155) fixed; :661 per-user active count fixed; response.cancel + interrupt() call site :257 fixed; ADR-121226-9f2e still `status: Proposed` with walkthrough evidence tables.

## What worked
- Every locally-reproducible failure from prior rounds is fixed and proven green at HEAD (commands and counts above).
- Proved the acceptance-state ratchet failure is develop-wide: identical 41.5529/46.1598 FAIL at base, so the branch (adds only a `Proposed` ADR, excluded from DECISION_TAKEN per scripts/check_ac_state_impl.py:166) did not cause it. Banking the fall is a repo-level owner action (--bank), out of this lane's scope.
- No tree edits: check-ac-state writes quality/ac-state.json (gitignored); worktree stayed clean until this retro.

## What didn't
- AC1/AC2/AC3 real-provider + paired device/browser + real-browser privacy evidence: absent per ADR-121226-9f2e evidence table ("Real-provider walkthrough still required", "Paired device/browser scenario reports not yet collected", "Real-browser audio-privacy verification still required"). Not producible by a worker.
- AC4: ADR is `status: Proposed`; owner ratification outstanding ("recommendation cannot be self-accepted").
- Gate C at final head: UNVERIFIED locally — `docker ps` shows live shared maistro-engine/maistro-postgres/maistro-litellm/maistro-langfuse/maistro-hive-conductor with the exact fixed container_names (docker-compose.yml:7,204,245,293,317); teardown prohibited. Captured success exists only for old PR head 6ca72a8e65ed, not 8075c4aee1. PR #2817 captured mergeable_state=dirty (old head; push prohibited).

## What might work next
- Owner: decide native-duplex vs canonical-text readback semantics; ratify/amend ADR-121226-9f2e (AC4).
- Owner/consented user: real-provider two-turn/barge-in/text/return/end walkthrough + paired #2809 device/browser reports; wire-silence after mute/end (AC1–AC3).
- CI/owner: bank the develop-wide design_coverage fall with `--bank` at develop level (identical FAIL at b186f8b8 proves it is not branch debt).
- Run canonical Gate C on a disposable clean-Docker runner at 8075c4aee1; push the reconciled branch to clear PR dirty state.
