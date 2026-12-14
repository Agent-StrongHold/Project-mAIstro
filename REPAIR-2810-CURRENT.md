# Issue 2810 repair snapshot

- Assigned item only: #2810; starting HEAD aa83d4d75cad30790fd37ea85f67a2d07a5ccb0c; base c8580af36f82d78cbc152863e49daeb70638d924. Initial tree clean.
- Frozen scope: existing live-voice implementation, adjacent backend/frontend tests, ADR-121226-9f2e, supplied check-0.log through check-4.log, required vulture gate. No GitHub operations or enumeration refresh.
- Assumption: writer role (explicit repair assignment). Gate C in_progress is not evidence of a failed install. Real-provider/owner acceptance cannot be fabricated from mocked checks.
- Issue criteria extracted from supplied dispatch: AC1 real provider two turns/barge-in/text roundtrip/End/artifacts; AC2 paired instrumented device scenarios; AC3 privacy and lifecycle failures; AC4 comparison/privacy/cost/rollback/owner graduation.

## Checkpoint 1

Supplied check-0 through check-4 logs: dependency sync, lint, format, 66 focused tests, and backend suite inventory (5591 identities) all report success. Independently executed exact vulture gate: 1195 findings / 1195 reviewed identities, zero unclassified, exit 0. No ledger change warranted. Independently ran focused voice/CSP pytest: 66 passed; Node transport tests: 3 passed. Test doubles do not prove real-provider graduation.

Read full Proposed ADR-121226-9f2e and routes; inspected transport speech_started/capture/mute/interrupt paths and fake provider fixture. Prior barge-in finding is stale: speech_started now calls interrupt(), which sends response.cancel. Initial guessed ADR filename did not exist; resolved actual path locally before reading. No production defect established by these results.

## Final validation and disposition

Executed independently (all exit 0):

- `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: 1195 reviewed identities, 1195 findings, zero unclassified.
- `uv run pytest packages/hive-conductor/backend/tests/test_voice_live_sessions.py packages/hive-conductor/backend/tests/test_csp.py -x -q`: 66 passed (dependency deprecation warnings only).
- `node --test packages/hive-conductor/frontend/tests/voice-live-transport.test.mjs`: 3 passed.
- `uv run python scripts/check_enumerations.py`: no new gaps.
- `uv run python scripts/check-frontend-typed-client.py`: 14 raw fetch, 67 hand-typed declarations tolerated, none new.
- `uv run python scripts/check-security-inventory.py`: 67 paths and 26 inventory rows match.
- `uv run ruff check .`: all passed.
- `uv run ruff format --check .`: 8024 files formatted.

Read Accepted ADR-083026-5fab: Run identity remains canonical; no scheduler, authorization, event or execution authority changed. Current usage report filters active count by user (services/voice_live.py:658), refuting the stale cross-user-count finding.

| Criterion | Evidence and remaining gap |
| --- | --- |
| AC1 | Backend tests exercise real routes with FakeNativeProvider (test_voice_live_sessions.py:57). Transport handler now cancels on speech. Real-provider two-turn/barge-in/text roundtrip/End walkthrough and authorized artifact comparison **UNVERIFIED**. |
| AC2 | Report tests in passing backend suite; paired task scenarios with device/browser versions, measurements and failures **UNVERIFIED**. |
| AC3 | Passing backend lifecycle/security tests and three queued-audio/late-capture transport tests; real-browser wire privacy and full failure matrix (including revoked membership and late completion) **UNVERIFIED**. |
| AC4 | Proposed ADR-121226-9f2e:112–135 documents gaps, privacy/metering and rollback; owner-reviewed comparative graduation recommendation **UNVERIFIED**. |

Hosted Gate C completion is **UNVERIFIED**: supplied in_progress label is not a failed command, and local dependency sync is not hosted completion. No provider session or paid/consented audio run attempted without authorized deployment details. No tests changed, so no inventory delta is required. No code, quality ledger or grant changes justified by reproduced checks.

Changed deliverables this round: this report and ATTEMPT-RETRO.md. BLOCKED on acceptance evidence, not a reproduced deterministic gate defect.

## Round: develop-sync merge resolution and revalidation at merged head

Incoming worktree was mid-merge of `origin/develop` 5fe850ae0 (#2888 epic decomposition) with a single conflict in `ATTEMPT-RETRO.md`; resolved in place as L2810-primary with the develop-side #2888 retro preserved as a labeled appendix (repo precedent), committed as merge `84b8440036a711289e31366e5bc7cb38683b5aa7`. `git diff --numstat` against pre-merge HEAD shows zero `quality/` drift from the merge (the 60-row `shipped-surface-truth.json` delta vs develop is this lane's own intentional addition).

Re-ran every previously failing or named gate at the merged head, all exit 0: ruff check, ruff format --check (8029 files), focused voice/CSP pytest (66 passed), backend suite inventory (5591 identities, ok), exact vulture CI argv + baseline gate (1195/1195, base 5fe850ae0 vs candidate 84b8440036), `check_enumerations.py` (no new gaps), `check-frontend-typed-client.py` (none new), `check-security-inventory.py` (67 paths / 26 rows match), root `tests/test_http_client_sites.py` + `tests/test_shipped_surface_truth.py` (52 passed — supersedes the stale "3 FAILED" finding), `node --test voice-live-transport.test.mjs` (3 passed).

No code, test, ledger or grant change is justified: the merge touched only planning docs and retros; every deterministic check passes; AC1–AC4 remain owner-evidence items (ADR-121226-9f2e:114–119). Hosted Gate C remains in_progress — not a reproducible failure. Dispatch driver's five supplied checks (check-0..4) all returned 0 and the prior attempt's failure was a model-provider API error, not a tree defect. Snapshot status: checked 1, done 0, skipped 0, errors 0; next: owner runs consented provider/browser walkthrough at final SHA, supplies paired reports, reviews the recommendation and confirms hosted Gate C. Do not repeatedly dispatch this unchanged evidence-only blocker as a scanner repair.

## Round: develop sync completed, one real AC3 gap repaired (headset removal), full revalidation

Incoming tree was mid-merge again (merge of `0d811a23` = `origin/develop~1`, the #2886 lane, with `ATTEMPT-RETRO.md` + `docs/adr/ADR-INDEX.md` conflicted). Backed up (`../incoming-2810-midmerge*.patch`), resolved in place (both ADR rows kept, date-ordered; L2810 retro primary with develop-side retro as labeled appendix), committed merge `46afedd356`; then merged the stated develop base `09ad85d61e` (one more conflict, `ATTEMPT-RETRO.md`, same resolution) as `b45e83455b`. `git merge-base --is-ancestor 09ad85d61e HEAD` true; `git diff --numstat origin/develop -- quality/` = `60 0` (this lane's own shipped-surface rows; nothing lost).

Prior findings re-verified against code, not summaries: (a) `services/voice_live.py:43,188` uses `shared_client` — fixed; (b) `/v1/voice/live` is in the trusted base at `scripts/check_enumerations.py:173`, gate "no new gaps" — fixed; (c) typed-client gate "none new" (hand-typed wire types tolerated and banked) — gate green; (d) `design_coverage` attribution **refuted by definition**: `check_ac_state_impl.py:850-851` excludes `Proposed` ADRs from the denominator and ADR-121226-9f2e is `status: Proposed`; `--show-bounds` confirms the folded floor `46.1598` at base `09ad85d61e`; the measured value needs the hosted stack (`--run-tests` = `pytest -m ac` over 12 roots, 2559 tests, 80 collection errors without services) — UNVERIFIED locally, not attributable to this lane; (e) `usage_report` filters `active` by `user_id` — fixed; (f) `speech_started` → `interrupt()` → `response.cancel` — fixed.

**Real defect found and repaired** (issue session design: "Handle … headset removal … Never leave an orphaned mic"): no `track.onended` listener existed on the capture track (`grep onended` hit only the playback source; the e2e fake declared a slot no scenario fired). A device lost mid-session left the plate on "Listening · Live ON" over a dead mic. Fix `1caa04f15e`: transport attaches `onended`, reports via new optional `onCaptureEnded`, gates the sender after loss, detaches before `stop()` in `close()`; plate defaults to stop with an explicit alert and `release("disconnected")`, deliberate restart only. Tests: Node transport +2 (fails pre-fix `expected 1 / actual 0`), Playwright +1 (`d1b1a8f88e`; fails pre-fix with the plate still "Listening · Live ON"). Inventory note `2810-live-voice-headset-removal.md` (+0 pytest). ADR AC3 row updated.

Gates at `d1b1a8f88e`, all exit 0: ruff check / format (8037 files), vulture exact CI argv (1195→1195), enumerations, typed-client, security-inventory, suite inventory (5591 ok), focused pytest (66), root surface tests (52), node transport 5/5, Playwright 6/6 (Chromium), frontend lint + keyboard check, `tsc --noEmit` ×2, `npm run build`, a11y floors, API routes, ADR index/status-language/citation/contract-markers/lifecycle provenance gates, doc links, merge markers, monorepo layout. Gate C: pre-flight steps reproduced locally (proof-link files + `--help`, clean starting state); the Docker install smoke is hosted-only at the final SHA — UNVERIFIED here.

AC status unchanged in kind: AC1 real-provider walkthrough, AC2 paired device reports, AC3 real-browser wire privacy/failure matrix (now including physical headset removal), AC4 owner ratification remain owner evidence per ADR-121226-9f2e evidence table. No ledger/grant edits were warranted.

## Round: independent re-verification at 5d59638f (verifier/writer; no code change)

The prior attempt died on a model-provider API error mid-round; its driver checks (check-0..4: uv sync, ruff check, format, 66 focused pytest, backend suite inventory 5591) are all RC=0 — inspected, then re-proven first-hand at `5d59638f0e82` (tree clean, `git status` empty): exact-CI-argv vulture `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` → RC=0, 1195 reviewed identities / 1195 findings, base 09ad85d61e vs candidate 5d59638f; ruff check + format (8037 files); focused voice/CSP pytest 66 passed; root `tests/test_http_client_sites.py` + `tests/test_shipped_surface_truth.py` 52 passed; node transport 5/5; `check_enumerations.py` (tolerated gap = `/v1/voice/intent` only, no new), `check-frontend-typed-client.py` (14/67, none new), `check-security-inventory.py` (67 paths / 26 rows), `check-suite-inventory.py --suite packages/hive-conductor/backend/tests` (ok). Prior findings re-checked in source, not summaries: `shared_client` at services/voice_live.py:43,188; per-user `active` filter at :619; `/v1/voice/live` classified at scripts/check_enumerations.py trusted base; `speech_started` → `interrupt()` at voiceLiveTransport.ts:252; capture `track.onended` → `onCaptureEnded` at :305/`VoiceLiveControls.tsx:215`. `check-ac-state.py --show-bounds` → floor `design_coverage 46.1598`, RC=0; the script's own docstring (check_ac_state_impl.py, "`Proposed` is excluded") plus the ADR's `status: Proposed` refute the stale design_coverage-regression finding by definition. `git fetch origin develop`: origin/develop is still 09ad85d61e and `merge-base --is-ancestor` true — no sync pending.

Playwright e2e at this head: first full-suite run failed 1/6 (re-latch scenario, poll timeout at voice-live-control.spec.ts:501 waiting for the new session's `turn_committed`) with 2 did-not-run; targeted re-run passed 1/1 and the immediate full-suite re-run passed 6/6 in Chromium including the headset-removal scenario. Mechanism matches the cold-run mock-provider race already repaired and recorded at 8f7e716d03; no product defect reproduced, so no speculative spec repair. Login during e2e went through the running local Conductor on 8101 (setup_complete, pmuser) with every voice-live surface intercepted browser-side per the spec's own design.

Gate C local feasibility assessed with inspected evidence, not assumption: the host already runs the shared staging stack (`docker inspect`: containers maistro-engine/postgres/litellm/hive-conductor belong to compose project `maistro-staging`, working dir another worktree), this repo's docker-compose.yml pins the identical `container_name`s (lines 7, 204, 245, 293, 317), and host ports 8000/8101 are already bound by it (`ss -tlnp`). Gate C's "Prove clean starting state" step runs `docker compose down -v --remove-orphans`, which here would destroy that shared stack and its volumes — so a faithful local run is destructive in this environment and was not attempted; the hosted run remains the evidence path.

Disposition: NEEDS-DEEP-REVIEW (verification round, not graduation approval). Checked: 1 issue; done: full first-hand gate battery + e2e + Gate C feasibility; skipped: destructive local Gate C variant; errors: 0 (1 documented e2e cold-run flake, passes on re-run). AC1 (real provider, two turns, barge-in, text↔voice, End), AC2 (paired instrumented device/browser reports), and AC4 (owner-reviewed graduation recommendation) remain owner-evidence per ADR-121226-9f2e:114–119; AC3's worker-runnable parts are proven at this SHA. Changed files this round: this report and ATTEMPT-RETRO.md only.
