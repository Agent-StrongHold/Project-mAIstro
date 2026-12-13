# Attempt retrospective — lane L2724, issue #2724 (this worktree)

## What I tried
- Resolved the preserved develop-sync conflict left by the prior attempt: merge in progress of origin/develop `d1564fe1e275096b32e45b025d86ffc549932d8f` (the lane's pinned develop base) with only `ATTEMPT-RETRO.md` unmerged; verified every staged file is byte-identical to develop's side, backed the uncommitted state up to `../incoming-2724-salvage.patch` / `../incoming-2724-staged.patch`, combined the retros (this lane's primary, develop's #2829 round as appendix), and committed the merge resolution. No reset/clean/restore used.
- Earlier rounds (carried over): froze #2724 only at the assigned head, base `b51b303cfaced2402ce528fe1c4ab2a3850e9c94`; preserved the existing 20-commit implementation history. Read repository instructions, supplied context/prior result, accepted ADRs 081426-1f7c, 082826-d9f5, 090726-9a4e, and proposed 120826-b7f4 (not accepted authority).
- Inspected certification script/ledger, canonical settlement and startup composition, HTTP/PG continuation and adversarial test assertions. OIDC assurance is not exact-effect approval signing; stronger approval paths must not be bypassed.
- Ran `uv sync --locked --extra dev`, `uv run ruff check .`, `uv run ruff format --check .`, CI-exact vulture, certification preflight/strict gate, vector/certification pack, scoped core/server PG packs, backend HITL selection, inventory and `git diff --check`.
- Reused the confirmed issue-owned PG18 container with required-PG guards, independently queried migration 077; no reset/migration/service restart. Kept credentials out of notes/log commands.
- Updated only `docs/testing/issue-2724-current-attempt.md` and this retrospective. No tests added/removed; inventory notes need no delta. No quality-ledger/grant changes or GitHub mutation.

## What worked
- The develop sync is now committed on the branch: merge of `d1564fe1` resolved in place with one combined `ATTEMPT-RETRO.md` (this lane primary, develop's #2829 round as labeled appendix); no other conflict existed — 17 staged files matched develop byte-for-byte.
- Sync, ruff check/format all exit 0 (8056 formatted files) in the pre-merge rounds.
- CI-exact `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: exit 0, 1196 reviewed findings, unclassified 0. No genuine exact-debt repair identified.
- Fresh vector/certification pack: 188 passed, 1 documented strict xfail (reference in-memory reconstruction, not production restart proof).
- Fresh required-PG core pack: 147 passed; server pack: 50 passed; zero skips, exits 0. Includes real OIDC/JWKS, independent progress, durable races, HTTP cancellation refusal, SIGKILL/restart and recovery of the same canonical Run.
- Fresh backend HITL regression: 90 passed / 5391 deselected; suite inventory: 21 suites match, zero duplicate identities.
- Preflight: ADMISSIBLE 9/9 at assigned SHA, exit 0. Raw pytest/preflight results are this job's `worker-*.log` and `worker-certification.json`.
- Base resolves and is an ancestor; only three docs differ from prior battery commit `9cb219c44bf547f1668aa0b6f33e035c9e09c705`. Did not treat prior pass claims as freshly executed evidence.

## What didn't
- Strict gate exits 1: `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`. Ledger remains `exit_ready:false`, `candidate_sha:null`, `claims:{}`. Hosted candidate CI and deployed email/Entra/Google/UI/policy-required signing UAT remain UNVERIFIED.
- Job manifest has `checks: []`; no supplied `check-*.log` in the job directory (18th round). All 576 primary comments carry lane progress/retro markers; no separate owner certification artifact established.
- Context-summary parser: `AttributeError: 'list' object has no attribute 'get'`; second parser assumed page wrappers and returned zero. Historical check totals left UNRESOLVED, not evidence. Captured check refs are not the assigned candidate SHA.
- Two checkpoint edits failed exact matching (`Could not find edits[0]` / `Could not find edits[1]`); reread the small retrospective and applied the correct unique replacement without discarding work.
- Prior attempt died mid-merge (outcome `failed:rate_limited` with `<<<<<<< HEAD` fragments), leaving 17 resolved-but-uncommitted files and one unmerged path; salvaged and completed rather than restarted.

## What might work next
- Release owner supplies hosted CI and deployed whole-path positive/negative UAT for both Entra and Google at an exact candidate SHA, including delivered email, scoped UI and policy-required signature over the exact effect.
- Populate the existing certification ledger only from those artifacts; require `uv run python scripts/check-external-interaction-certification.py --gate` exit 0 and rerun required-PG legs at that candidate.
- Watch CI on this branch post-sync: exact-debt-ledger, shipped-surface-truth, suite inventory should stay green with develop's #2841 changes merged in.
- Do not repeat identical local scans without new owner artifacts or an actual failing command. Checked=1 issue, done=1 bounded assessment, skipped=0 issues; certification remains BLOCKED, not repaired by documentation.

### Appendix — retro from origin/develop d1564fe1 (issue #2829 repair round, writer)
- Resolved the preserved develop-sync conflict: merged origin/develop (b51b303cfa) — ATTEMPT-RETRO.md combined (this lane's retro primary, develop's L41 retro kept as a labeled appendix), 41-draft.md merged cleanly (`11ca101c4c`).
- Fixed a real missed gate the prior rounds never reached: the two new POST `/pack-promotions/{request_id}/approve|reject` routes were in the committed `openapi.json` but NOT in `packages/hive-conductor/frontend/src/api/types.gen.ts` (0 references). CI's `test` job step "Generated API types match the backend's OpenAPI document (#1048)" would fail — it was masked at 9f638d5920df because the job died earlier on shipped-surface-truth (steps run in order). Regenerated with CI's exact commands and committed (`e30b67445b`, +106 lines, exactly the two operations).
- Proved `exact-debt-ledger` (the assigned gate) with CI's exact three steps: `check-ratchet-provenance.py` (RATCHET_BASE_REV=origin/develop) exit 0; `check-shipped-surface-truth.py` exit 0; `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exit 0 — 1196/1196 reviewed, unclassified 0, no ledger amendment needed.
- Ran the acceptance suites: new pack suites 101 passed; unchanged charter/recovery/replay 114 passed/18 PG-gated skips; PG legs on a disposable pgvector:pg18 container (alembic head applied): restart/replay 38 passed, store/pack suites 82 passed; pause-wakers 34 passed; shipped-surface tests 45 passed; hive backend full 5426 passed; root tests/ (CI `test` payload env) 7123 passed; maistro-core full 19422 passed; durable_runs subtree 963 passed.
- SAST: bandit with security.yml's exact argv on the three CI-scanned trees — Medium+ count 0. ruff check + format --check clean. Suite inventories (hive backend, maistro-core) still match. Hive frontend `npm run lint` + `npm run build` pass with the regenerated types.
- The 4 "hard kill after finalize boundary" PG failures were NOT a branch regression: against the shared stack DB (live `maistro-hive-conductor` container attached) the due run is stolen by that container (`resumed == 0`); on a disposable isolated PG all 38 pass.
- Running PG-gated suites against the long-lived shared stack DB is unsound while the conductor container is up: `test_hard_kill_after_each_finalize_boundary_recovers_exactly_once[postgres-*]` failed with `assert 0 == 1` on `resumed` — cross-process interference, not code.
- `npm run gen:api` without `npm ci` silently no-ops (`openapi-typescript: not found`), making a naive `git diff --exit-code` echo claim "TYPES MATCH" falsely.
- Owner/next: watch CI on `e30b67445b`; pack proposal sources stay deterministic proxies until the pack contract issue lands real eval gates; `EVOLVE_SEARCH_MODE` default stays `tournament` until ADR-088 closeout records the flip (retirement date 2027-03-31); always run PG legs against a disposable container.

### Appendix — retro from origin/develop b51b303cfa (lane L41, coordination-draft deliverable, job 730024d4a36440c08ab7baac83764d83)
- Traced 41-draft lineage: stages 1-2 landed (#2583 b420ef922d, #2606 721da486d5); findings A/B/C re-verified repaired in source at head 5eb655390f; owner decisions Q1-Q4 recorded on #1845 (closed 2026-11-30); docs-only §8 amendment (+90 lines) validated with check-doc-links.py (0 broken).
- Remaining: owner answers Q5-Q7, physical two-process PG fault-injection proof, parent #41 reclose after §8.4 items 1-2 are evidenced.
