## What I tried
- Scoped work to #2810 at 82119fd4. Saved the incoming worktree and index diffs to `../incoming-2810*.patch`. Finished the existing merge of b186f8b8; `git fetch origin develop` confirmed the same SHA.
- Reconciled the generated module count in `quality/reachability-baseline.json` and its digest in `quality/stale-baseline-inventory.json`; kept the merged shipped surfaces and upstream implementation. No debt identities, permissions, product code or tests changed in the resolution.
- Checked issue ACs against the proposed ADR, the accepted session-turn ADR, Chat's canonical reply path, the transport tests, job check-0 through check-4 logs and Gate C's workflow/preconditions.

## What worked
- Requested vulture invocation: 1195 reviewed identities, 1195 findings, zero unclassified. No vulture ledger amendment warranted.
- `uv run python scripts/check-reachability.py`: 1632 production modules, 75 unreachable. The CI stale-baseline drift gate passed for three artifacts; `capture-baseline-provenance.py --mode verify` reproduced all three.
- `uv run ruff check .` and `uv run ruff format --check .` passed. Focused backend voice-live/CSP pytest: 66 passed. Node voice-live transport tests: 7 passed, including queued frames after mute/end, interruption timing and headset loss. Driver suite inventory matched 5607 backend tests.
- Gate C installed-proof CLI prerequisite passed. No stack teardown attempted.

## What didn't
- Gate C needs a clean Docker daemon: `docker ps` shows `maistro-engine`, `maistro-postgres` and other live containers with the same fixed names as `docker-compose.yml`. Reusing or destroying those would not be a clean-install test.
- ADR-121226-9f2e: “Real-provider walkthrough still required” and “Paired device/browser scenario reports not yet collected.” Passing doubles do not prove wire silence on a device, full lifecycle/scope behavior, or graduation. `speakReply` asks the realtime provider to read canonical assistant text; that is not evidence of an owner-approved native duplex decision.
- A preliminary wrong script name returned “[Errno 2] No such file or directory”; reran the exact `.github/workflows/quality.yml` drift and provenance commands successfully.

## What might work next
- Run canonical Gate C on a disposable runner at the merged candidate. Keep Live opt-in. Owner: decide whether canonical-text readback meets the native requirement before ratifying/amending the ADR.
- Collect a consented real-provider two-turn/barge-in/text/return/end trace and matched #2809 device/browser measurements. Verify wire silence, revoked membership, late completion and draft preservation; attach redacted evidence to the recommendation.
