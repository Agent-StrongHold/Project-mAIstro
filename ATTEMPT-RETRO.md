## What I tried
- Froze #2724 only at assigned head `3635a5d9dc0b2deb28617eea316d542cba93d0c3`, base `b51b303cfaced2402ce528fe1c4ab2a3850e9c94`; initial tree clean, no salvage patch needed. Preserved the existing 20-commit implementation history.
- Read repository instructions, supplied context/prior result, accepted ADRs 081426-1f7c, 082826-d9f5, 090726-9a4e, and proposed 120826-b7f4 (not accepted authority).
- Inspected certification script/ledger, canonical settlement and startup composition, HTTP/PG continuation and adversarial test assertions. OIDC assurance is not exact-effect approval signing; stronger approval paths must not be bypassed.
- Ran `uv sync --locked --extra dev`, `uv run ruff check .`, `uv run ruff format --check .`, CI-exact vulture, certification preflight/strict gate, vector/certification pack, scoped core/server PG packs, backend HITL selection, inventory and `git diff --check`.
- Reused the confirmed issue-owned PG18 container with required-PG guards, independently queried migration 077; no reset/migration/service restart. Kept credentials out of notes/log commands.
- Updated only `docs/testing/issue-2724-current-attempt.md` and this retrospective. No tests added/removed; inventory notes need no delta. No quality-ledger/grant changes or GitHub mutation.

## What worked
- Sync, ruff check/format all exit 0 (8056 formatted files).
- CI-exact `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1196 reviewed findings, unclassified 0. No genuine exact-debt repair identified.
- Fresh vector/certification pack: 188 passed, 1 documented strict xfail (reference in-memory reconstruction, not production restart proof).
- Fresh required-PG core pack: 147 passed; server pack: 50 passed; zero skips, exits 0. Includes real OIDC/JWKS, independent progress, durable races, HTTP cancellation refusal, SIGKILL/restart and recovery of the same canonical Run.
- Fresh backend HITL regression: 90 passed / 5391 deselected; suite inventory: 21 suites match, zero duplicate identities.
- Preflight: ADMISSIBLE 9/9 at assigned SHA, exit 0. Raw pytest/preflight results are this job's `worker-*.log` and `worker-certification.json`.
- Base resolves and is an ancestor; only three docs differ from prior battery commit `9cb219c44bf547f1668aa0b6f33e035c9e09c705`. Did not treat prior pass claims as freshly executed evidence.

## What didn't
- Strict gate exits 1: `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`. Ledger remains `exit_ready:false`, `candidate_sha:null`, `claims:{}`. Hosted candidate CI and deployed email/Entra/Google/UI/policy-required signing UAT remain UNVERIFIED.
- Job manifest has `checks: []`; no supplied `check-*.log`. All 576 primary comments carry lane progress/retro markers; no separate owner certification artifact established.
- Context-summary parser: `AttributeError: 'list' object has no attribute 'get'`; second parser assumed page wrappers and returned zero. Historical check totals left UNRESOLVED, not evidence. Captured check refs are not the assigned candidate SHA.
- Two checkpoint edits failed exact matching (`Could not find edits[0]` / `Could not find edits[1]`); reread the small retrospective and applied the correct unique replacement without discarding work.

## What might work next
- Release owner supplies hosted CI and deployed whole-path positive/negative UAT for both Entra and Google at an exact candidate SHA, including delivered email, scoped UI and policy-required signature over the exact effect.
- Populate the existing certification ledger only from those artifacts; require `uv run python scripts/check-external-interaction-certification.py --gate` exit 0 and rerun required-PG legs at that candidate.
- Do not repeat identical local scans without new owner artifacts or an actual failing command. Checked=1 issue, done=1 bounded assessment, skipped=0 issues; certification remains BLOCKED, not repaired by documentation.
