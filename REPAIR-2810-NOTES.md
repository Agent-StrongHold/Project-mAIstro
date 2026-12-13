# Issue #2810 repair checkpoint

Frozen scope: issue #2810 only, assigned branch/worktree, starting HEAD f9653a96963e514c97f69e9ef0929a1edfe109bf, base 45850601b46e9afdbef7790ebf71b769ce264179. No remote enumeration or mutations.

Dispatch snapshot inspected: issue body and supplied check-0..4.log. Logs report dependency sync, lint, format, 66 tests and 5590-test inventory passing. These are not evidence of real-provider/browser graduation. AC1/AC2 and owner review in AC4 require external walkthrough evidence; AC3 additionally requires real-browser wire validation.

Assumption: writer lane (explicit assigned repair); run requested vulture exact-debt gate before considering any ledger amendment. Gate C in_progress is not a diagnosed code failure. Do not alter execution authority or enable default availability.

Requested exact vulture command executed: PASS, 1196 reviewed identities / 1196 findings, unclassified 0, never_allowlist 0; assigned merge base 45850601b46e. No ledger amendment justified. Proposed voice ADR explicitly lists outstanding real-provider/browser/owner evidence. Existing privacy inventory note documents standalone Node regression command. Architecture search confirms service does not admit turns, per-user active count and transport speech_started -> interrupt(); a combined rg command returned 1 because its final top-level test-definition pattern did not match indented tests (not a test failure).

Independent focused validation: Node shipped-transport regression tests 3/3 pass; backend voice sessions + CSP + security headers 74 passed (pytest dependency deprecation warning only). Read accepted ADR-083026-5fab: supplied turn identity, canonical Run identity, at-most-once persistence; no competing authority changes needed. Initial read of a guessed ADR filename returned ENOENT; resolved existing ADR filename and read it, no implementation based on missing file. No new tests this round, so existing inventory notes remain sufficient.

Final gates: `uv run ruff check .` PASS; `uv run ruff format --check .` PASS (7979 files); security inventory PASS (67 paths, 26 rows); enumeration PASS (no new gaps); frontend typed client PASS (14 raw fetch / 67 hand-typed tolerated, none new). No product or quality-ledger changes warranted by actual evidence.

Outcome: BLOCKED, not graduation-ready. AC1 real-provider two-turn/barge-in/text roundtrip/end UNVERIFIED; AC2 paired device/browser task reports UNVERIFIED; AC3 real-browser wire privacy and full failure matrix UNVERIFIED (74 backend / 3 transport tests pass); AC4 owner ratification UNVERIFIED (Proposed ADR exists). Hosted Gate C for final commit UNVERIFIED; supplied in_progress is not proof of failure or success. Checked 1 issue, done 0 graduation items, skipped 0, errors 0 validation commands. Next: owner-run consented provider/browser evidence and hosted clean install on final SHA.

## Verification round 2 (2026-12-13, head 0b3760ce57)

Re-proved the prior round's claims first-hand instead of trusting them, then
synced the lane with develop. Every prior scanner finding is closed at this
head: voice_live.py active count is per-user (`sum(... if s.user_id == user_id)`,
services/voice_live.py:658); voiceLiveTransport.ts `speech_started` now calls
`interrupt()` which sends `response.cancel` (:238→:244→:329), matching its
header comment; the security-inventory, enumeration, frontend typed-client
and vulture gates all pass with CI's exact arguments.

Develop sync: origin/develop moved to f757e65f2f (#2854/#2843/#2845 dep bumps
only) — merged clean as 0b3760ce57, no conflicts, no voice-live file overlap.
Post-merge validation, all exit 0: `uv sync --locked --extra dev`; ruff check
+ format (7979 files); pytest test_voice_live_sessions.py + test_csp.py +
tests/test_http_client_sites.py + tests/test_shipped_surface_truth.py (118
passed); `node --test packages/hive-conductor/frontend/tests/voice-live-
transport.test.mjs` (3/3); `npx playwright test --config voice-live.config.ts`
from packages/hive-conductor/tests/e2e (5/5, worktree frontend via Vite,
`npm ci` after the @vitejs/plugin-react bump); check-vulture-baseline.py
(packages/*/src --min-confidence 60 --exclude '*/third_party/*', 1196/1196
against the new base f757e65f2f); check_enumerations.py; check-frontend-
typed-client.py; check-security-inventory.py; check-suite-inventory.py
(--suite backend/tests); check-ac-state.py (writes gitignored
quality/ac-state.json; tree stays clean).

Known limitation of the Playwright evidence: the Conductor answering on
localhost:8101 in this environment is the standing fleet-deploy deployment
(container built 08:30 today; its backend has no voice_live.py), so the spec's
non-intercepted requests (login) hit that deployment while all voice
control-plane and provider-boundary requests are intercepted in-browser and
the SPA under test is this worktree's Vite build. Backend authority is covered
by the pytest suite run from this worktree. No test delta this round (no
additions/moves), so the recorded inventory notes remain sufficient. The
outstanding AC1/AC2/AC4 and real-provider AC3 wire evidence is unchanged and
remains owner-run: register a consented native provider, demonstrate two
hands-free turns, natural barge-in, text↔voice roundtrip and explicit end,
collect paired device/browser task reports, and ratify ADR-121226-9f2e.
