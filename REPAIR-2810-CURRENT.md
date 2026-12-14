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

Changed deliverables this round: this report and ATTEMPT-RETRO.md. BLOCKED on acceptance evidence, not a reproduced deterministic gate defect. Snapshot status: checked 1, done 0, skipped 0, errors 0; next: owner runs consented provider/browser walkthrough at final SHA, supplies paired reports, reviews the recommendation and confirms hosted Gate C. Do not repeatedly dispatch this unchanged evidence-only blocker as a scanner repair.
