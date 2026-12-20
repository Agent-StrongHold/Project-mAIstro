# Attempt retrospective — lane L2810, round 2026-12-20 (current attempt, head 65fdefc4cc)

## What I tried
- Salvaged the in-flight develop sync: worktree was left mid-merge of a2d6ae9cb1 (PR #3155 epic slices) with one conflict in ATTEMPT-RETRO.md; resolved in place preserving both retrospectives (L2810 primary, L3115 as labeled appendix) and committed as b451a9ccc1. Then merged origin/develop to the assigned base 7673804638 (checkov/express-rate-limit/pgvector bumps, no source conflicts) as 65fdefc4cc.
- Re-ran the full lane gate battery at the new head: ruff check/format; CI-exact vulture (`check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`); focused pytest (test_csp.py, test_voice_live_sessions.py, tests/test_http_client_sites.py, tests/test_shipped_surface_truth.py); transport node tests; security-inventory; check_enumerations; check-frontend-typed-client; check-adr-index; `maistro_registry.cli lint . --strict`; capture-baseline-provenance --mode verify; check-stale-baselines (CI-exact with --inventory); check-reachability; check-suite-inventory.
- Reproduced the ac-state gate failure locally (`scripts/check-ac-state.py --run-tests --ratchet`, RC=1) and traced its mechanism: bound = fold of 64 tracked notes at the develop base, floor 46.3207 (max note 46.9377 grant-lowered via quality/ratchet-authorizations.json), candidate measures 42.2035.
- Proved the ac-state failure develop-wide: `git diff origin/develop HEAD -- docs/adr docs/specs` is exactly one `status: Proposed` ADR + ADR-INDEX row, and Proposed ADRs are excluded from design_coverage (check_ac_state_impl.py:868), so the measured corpus is identical to develop's.
- Re-verified the two prior code findings are fixed in source with tests: per-user active count (services/voice_live.py:659-661 + test_voice_live_sessions.py:662) and barge-in cancel drift (frontend/src/lib/voiceLiveTransport.ts:249-257 → interrupt() :354-362 sends response.cancel).
- Updated repair-2810-handoff.md with a dated round addendum carrying the fresh evidence and acceptance mapping.

## What worked
- Every lane-scoped gate is green at 65fdefc4cc: vulture 1256 reviewed = 1256 findings vs base 767380463812 (unclassified 0, no ledger amendment); focused pytest 120 passed; transport node tests 7 passed; enumerations/typed-client/security-inventory "none new"; adr-index, registry lint --strict, provenance verify, stale-baselines (3 artifacts), reachability (1695/78) all PASS; suite inventory 21 suites / 43559 node IDs, zero duplicates, unchanged (no inventory note needed — no tests added).
- The supplied check-*.log files reproduce green: check-1 lint, check-2 format, check-3 pytest 68 passed (stale-build cause previously resolved by rebuilding; dist re-checked: no data:font in built CSS), check-4 inventory match.
- Local ac-state reproduction (fail, RC=1, exact message `design_coverage: 42.2035 falls below the floor of 46.3207`) turned an ambiguous prior CI finding into precise evidence with a corpus-diff proof of develop-wide scope.

## What didn't
- `check-ac-state.py --run-tests --ratchet` fails at this head and would fail identically on origin/develop — the repository moved away from its recorded state (floor 46.3207 vs measured 42.2035). Not caused by this branch; not lane-repairable: the sanctioned floor correction is a reviewed grant read from the merge base (two merges, prohibited for this lane to author), and restoring ~4.1 points over 87 zero-coverage taken decisions is develop scope, not #2810 scope.
- AC1 (real-provider walkthrough), AC2 paired device/browser scenario reports, AC3 real-browser audio-privacy verification, and AC4 owner ratification of ADR-121226-9f2e remain UNVERIFIED — they need a consented owner/user against a registered provider; cannot be fabricated by a code lane.
- Canonical Gate C not run: docker ps shows four fixed-name shared services (maistro-engine/postgres/litellm/hive-conductor); teardown would affect shared services. in_progress at evaluation is not failure evidence.

## What might work next
- Owner: decide/ratify ADR-121226-9f2e (native-duplex vs canonical-text read-back semantics is recorded in the ADR's reconciliation section; ratification is the owner's call), then execute AC1 walkthrough, AC2 paired scenario reports, and AC3 real-browser privacy checks against one registered provider with approved budget; keep Live opt-in until then.
- Develop-level: correct the ac-state design_coverage floor via the reviewed two-merge grant flow (land grant, then bank the fall) or restore develop-side coverage; this unblocks every open PR, not just this lane.
- Run canonical Gate C on a disposable CI runner at the final commit; treat in_progress as pending, not failure.
- See repair-2810-handoff.md round addendum (dated 2026-12-20, head 65fdefc4cc) for the full gate battery and acceptance mapping.

---

# Historical appendix (preserved from prior rounds and merged lanes; headings demoted)

## Prior L2810 round (head be61486355) — what I tried
- Preserved incoming unfinished merge in ../incoming-2810.patch and ../incoming-2810-index.patch; froze scope in repair-2810-handoff.md.
- Read repository instructions, supplied dispatch/check logs, proposed audio ADR and accepted containment/idempotence ADRs.
- Resolved ADR-INDEX.md with both entries, regenerated frontend types.gen.ts from OpenAPI, and re-derived reachability/provenance conflicts with capture-baseline-provenance.py.
- Ran production frontend build, ruff check/format, focused backend pytest, transport node tests, security/enumeration/typed-client/ADR/provenance gates and required vulture scan.
- Preserved all pre-existing staged develop changes; no provider calls, ledger grants, GitHub mutations or shared-stack teardown.

## Prior L2810 round — what worked
- OpenAPI dump (346 paths, 217 schemas), client generation and frontend build passed.
- Fresh build removed stale data-font artifact; test_csp.py + test_voice_live_sessions.py: 68 passed; voice-live-transport.test.mjs: 7 passed.
- Ruff check and format passed (5087 files); security inventory, enumerations, typed client, ADR index and provenance verify passed.
- All five incoming conflicts resolved in merge commit 4ce99a101741; generated data re-derived rather than hand-pinned.
- Post-merge CI-exact vulture passed: base 085731846706, 1256 reviewed = 1256 findings; no ledger amendment needed.
- Reachability passed (1695/78); HTTP-client/shipped-surface pytest: 52 passed; suite inventory: 5849/zero duplicates; stale-baseline gate: 3 artifacts passed.

## Prior L2810 round — what didn't
- Supplied check-3.log: "AssertionError: assert ['index-BJpAb62y.css'] == []"; stale build, resolved by rebuilding, no source patch needed.
- Pre-commit vulture scan: "New Vulture debt is not authorized by the trusted base." Comparison used b186f8b8 before merge completion; resolved after merge, no scanner debt added.
- Initial stale-baseline invocation: "error: the following arguments are required: --inventory"; corrected CI-exact invocation passed.
- ADR-121226-9f2e:116-119: "Real-provider walkthrough still required", "Paired device/browser scenario reports not yet collected", "Real-browser audio-privacy verification still required", "Owner ratification outstanding".
- Gate C needs clean disposable daemon; current docker ps has maistro-engine/postgres/litellm/hive-conductor. Its teardown would affect shared services; not run.

## Prior L2810 round — what might work next
- Owner must resolve native-duplex versus canonical-text read-back semantics and review ADR; keep Live opt-in.
- Consented owner/user should execute AC1 walkthrough, AC2 paired scenarios and AC3 real-browser privacy tests against registered provider with approved budget.
- Run canonical Gate C on disposable CI runner at final commit; in_progress is not failure evidence.
- See repair-2810-handoff.md for final gate results and acceptance gaps; no graduation approval claimed.

### Merged L3115 retro (epic #3115 decomposition, PR #3155 / commit a2d6ae9cb1) — what I tried
- Inspected job dir `/home/dev/maistro/jobs/773b50dc6c01400b99f3a65ad64ae641`: no `check-*.log` files exist (prior attempt died on a gemini provider 400 before any checks; prior `result.json` shows `checks: []`).
- Parsed `dispatch-context.json` (37 sources): epic #3115 body/ACs, sub-issues #3123/#3124/#3125, refs #3114/#62/#53/#459/#3113.
- Grounded every slice in code at head 0857318467: `canonical_store.py` (list_hitl_due 1271-1311, `_CANDIDATE_PAGES` L86, `TERMINAL_SETTLE_QUIET_PERIOD` L82, generic diagnostic 770-775, `terminal_recovery_event` 813-822), `fair_scan.py`, `continuation.py`, `recovery.py`, `attempt_executor.py`, ADR-081226-7248, shipped reachability in `hive-conductor/backend/routes/hitl.py:728`.
- Wrote the two contracted deliverables only: `docs/planning/epic-3115-slices.md` + `docs/planning/epic-3115-slices.json` (5 slices; existing #3123/#3124/#3125 mapped as reconciles-with owners, plus evidence and closeout slices for epic ACs 2 and 3). No product code touched.
- Validation: JSON contract check (5 items, exact `{"slug","title","p"}` keys, kebab slugs, P0-P3), line-anchor grep verification, `uv run python scripts/check-doc-links.py` (900 md files, 0 broken links).

### Merged L3115 retro — what worked
- One-shot context extraction from the cached dispatch JSON made zero GitHub API calls necessary.
- The head already contains partial fixes (`_CANDIDATE_PAGES`, quiet period, fair_scan), so slices are framed as proof-first, matching each sub-issue's "required skipped cases cannot establish completion" language.
- `check-doc-links.py` passed both before and after citation fixes.

### Merged L3115 retro — what didn't
- The prompt's "check-*.log files" do not exist for this lane — nothing to reproduce; recorded instead of guessing scanner findings.
- Issue line refs point at develop `0c2de7f5`; two of my first-pass citations were off by ~12 lines and were corrected against the head file.

### Merged L3115 retro — what might work next
- Supervisor: seed the 5 JSON slices into the backlog, then reconcile each against its existing GitHub owner (#3123/#3124/#3125) per `epic-3115-slices.md` §2 to avoid duplicate issues.
- Implementation lanes: start with slice 1 (`epic-3115-fair-deadline-progress`) and slice 2 in parallel; reuse `fair_scan.py` and #459's PG harness rather than new fixtures.
