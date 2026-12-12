## What I tried
- Sole frozen item #2724 at `ce8300af259ecfb8a91a69ebe3e6d67c2b314b74`; inspected log/diff/status first. Clean incoming tree; preserved all prior implementation. Supplied base c1ebe17811 already an ancestor; no merge or remote enumeration.
- Read repository instructions, Accepted hierarchy/consumer/HITL ADRs and Proposed interaction ADR; inspected canonical adapter, startup/router bindings, vector fixtures and OIDC door tests.
- Changed only `docs/testing/issue-2724-validation-ce8300af25.md` and this retrospective. No product/test/ledger/grant changes, no inventory delta.
- Ran CI-exact vulture, ruff check/format, certification preflight/strict gate, inventory, promotion surface, merge markers, certification/vectors and focused core/server regressions. Exact commands/results in the validation note.
- Strategy changed from repeated full batteries to the smallest evidence-driven assessment: reproduce the assigned debt failure first; do not invent debt or counterfeit production certification.

## What worked
- Vulture: 1196 reviewed identities = 1196 findings, unclassified=0; no ledger amendment warranted. Ruff check passes, format 8043 files clean.
- Certification preflight: ADMISSIBLE, landed=9/9; observed limitation explicitly says this is not deployed/PG/live-provider certification.
- Tests: 188 passed/1 strict xfail (certification+vectors); 46 passed/1 deliberately deselected PG node (server composition/gateway/real loopback OIDC); 125 passed (core OIDC/canonical forwarding/internal HITL).
- Inventory: 21 suites/41339 unique nodes match; promotion surface and merge-marker gates pass. Canonical settlement still delegates to settle_interaction; no parallel execution authority introduced.

## What didn't
- Strict certification gate exits 1: `#2724 ADMISSIBLE at ce8300af259ecfb8a91a69ebe3e6d67c2b314b74: landed=9/9 missing=none`; ledger remains `exit_ready: false`, `candidate_sha: null`, `claims: {}`.
- Historical driver failure reads `C901 lifespan is too complex (12 > 10)` at hive-conductor main.py:213:11; fresh full-tree ruff does NOT reproduce it. Current job has no check-*.log files, so driver verification is unavailable.
- Initial core command included a guessed path and failed exit 4: `ERROR: file or directory not found: packages/maistro-core/tests/interactions/test_external_principal.py`. Skipped missing item, validated remaining paths, reran successfully (125 passed). Worker error, not product defect.
- Real-PG legs were deliberately not rerun in this documentation-only assessment. Reference-store strict xfail and local synthetic OIDC/ASGI tests cannot prove deployed process restart, delivered email, Entra AND Google, scoped UI or policy-required exact-payload signing.
- Prior supplied result reports BLOCKED with checks=[]; repeated local passes cannot supply missing hosted candidate CI or deployed whole-path UAT.

## What might work next
- Authorized release operator: pin a candidate; obtain exact-SHA hosted CI and deployed Entra AND Google whole-path UAT (email, UI, signing, continuation, restart/replay/race, security negatives/cancellation); repair actual failures, then record authentic certification evidence.
- Driver: emit actual check-*.log files into the job directory; do not treat historical checks or empty checks arrays as this-head validation.
- Future worker: validate every test path before execution. Reuse prior implementation/PG artifacts if needed; do not repeat broad batteries solely to chase an owner-side release prerequisite.
- Progress: checked=1, done=1 assessment, skipped=1 missing-path item, errors=1 corrected command error; verdict BLOCKED. No push, merge, issue closure or GitHub mutation.
