# Issue #2724 — verifier/writer round at 8227771f36 (job fe5a32216a4d43f78932a31bd41c1422)

## Frozen scope and starting evidence

- One assigned item: #2724; branch `auto-2724-2724-certify-external-interaction-production`; exact starting head `8227771f368f4ba429c127baf062f018c3cad1b5`; develop base `c2053468724546f43a5488556ae0bb4ea11d3267`.
- Worktree inherited clean at the exact starting head (`git status` empty, `git diff --stat` empty). Prior implementation and stashes preserved untouched; no develop-sync conflict this round (`git merge-base --is-ancestor c205346872 HEAD` holds — the develop base is an ancestor).
- Driver verification: **no `check-*.log` files exist in the supplied job directory** (`/home/dev/maistro/jobs/fe5a32216a4d43f78932a31bd41c1422/` — only dispatch-context.json, events.jsonl, manifest.json, prompt.txt, state.json, receipt) — seventh consecutive round without driver logs. The driver's deterministic-check claim is UNVERIFIED; every check below was re-executed in-lane at this exact head.
- Dispatch context captured 2026-12-13T10:45:46Z (157 sources, 604 comments): newest #2724 comments end 10:00:57Z and are all lane progress/retro records. **No owner certification artifact** (no hosted CI run pinned to a #2724 candidate SHA, no deployed whole-path UAT).

## New hosted-CI enumeration from the frozen dispatch (AC4 sharpening)

- The only hosted CI run that could serve as a #2724 candidate — **PR #2751** (open draft, the A10 lane PR, head `fc8b692a`, verified an ancestor of this tree via `git merge-base --is-ancestor`) — is **RED: 9 failing checks** of 85: Coverage gate (publish-set floor + diff coverage), Quality gate (Pillars 1–4,7,8), Quality/Ruff, Quality/Route permissions, Quality/Enumeration coverage, coverage (root gates tree), test, lint-and-type-check, exact-debt-ledger; 1 skipped (MinIO), 75 success. It is also stale relative to this tree (this branch has advanced past it).
- The green hosted runs captured in the dispatch belong to **unrelated merged PRs**: #2836 (`30aa6249`, 85/85 success), #2841 (`b2211fc2`, 84 success + 1 skip), #2804 (`3296e2e9`, 82 + 3 skips), #2799 (`51200888`, 80 + 5 skips). Their heads are **not ancestors of this tree** (`git merge-base --is-ancestor` fails for each), so none is #2724 candidate evidence.
- No deployed Entra/Google whole-path UAT artifact exists anywhere in the frozen context. AC4 remains owner-side unmet; additionally the lane PR's hosted head is red and must be refreshed with a green run at the eventual candidate.

## Delta proof and executed checks (all at 8227771f36)

- Delta from the prior round's validated head: `git diff --stat bc868b65c2..HEAD` = **ATTEMPT-RETRO.md only** (19+/25−) — docs-only, so the prior code-state battery carries over; re-executed anyway per the no-trusted-claims rule.
- `uv run ruff check .`: **exit 0**, `All checks passed!`. `uv run ruff format --check .`: **exit 0**, 8071 files already formatted.
- CI-exact vulture `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: **exit 0**, `1196 reviewed identities -> 1196 findings`, base `c20534687245`, candidate `8227771f368f`, unclassified 0, `never_allowlist` 0. Clean — no ledger amendment (this is not a vulture CI-repair round).
- CI's default certification invocation `uv run python scripts/check-external-interaction-certification.py` (exact `quality.yml` line 2601 command): **exit 0**, verdict ADMISSIBLE (admissible=True, certified=False), Surfaces **9 landed, 0 partial, 0 absent**, candidate SHA `8227771f368f...` printed.
- Preflight `--require-admissible`: **exit 0**, `#2724 ADMISSIBLE at 8227771f36...: landed=9/9 missing=none`.
- Strict gate `--gate`: **exit 1** with the same ADMISSIBLE verdict — fail-closed closure semantics independently reproduced at this head (nothing is claimable while `exit_ready=false`).
- `uv run pytest tests/test_external_interaction_production_vectors_2724.py -q`: **34 passed, 1 xfailed** (the documented strict xfail `TestInviteReconstructionBoundary`; durable restart evidence is the real-PG process-restart leg below).
- `uv run pytest tests/test_external_interaction_certification.py -q`: **154 passed**.
- `uv run pytest packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py -q`: **6 passed** (canonical forwarding contract). `uv run pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q`: **34 passed** (internal HITL gateway regression, AC3).
- `uv run python scripts/check-suite-inventory.py`: **exit 0**, 21 suites match, 0 duplicate/byte-identical files. No tests added or removed this round → no `docs/testing/inventory-notes/` delta required.
- **Real-PG legs re-executed at this exact head** (retained issue-owned PG18 container `maistro-2724-fe241628-pg` at `127.0.0.1:55560`, `MAISTRO_REQUIRE_PG_LEGS=1`, migration head verified independently via asyncpg: `alembic_version` = **077**; no database reset or migration run):
  - Core: `packages/maistro-core/tests/interactions -q -rs` → **116 passed, 0 skipped**; plus `test_pg_invite_store.py test_pg_external_settlement_replicas.py test_pg_external_human_branch_requirements_2724.py test_mixed_frontier_independence.py test_parked_pause_guards_2724.py` → **48 passed, 0 skipped** (durable invite store incl. digest-only at-rest anti-vacuity, cross-replica one-use race, cancellation typed-contract refusal, independent human-branch progress, fail-safe pause guards).
  - Server: `test_external_oidc_door_2724.py test_process_restart_2724.py test_pg_external_continuation_2724.py test_interactions_gateway_2719.py test_interaction_invite_store_composition.py` → **50 passed, 0 skipped** (shipped OIDC verifier over real loopback JWKS, **real SIGKILL uvicorn restart → fresh-process settlement with replay refusal and audit read-back**, HTTP→real-PG canonical continuation with pool reconstruction and third-pool recovery, composition pins).
- Certification ledger `docs/testing/issue-2724-certification-evidence.json`: `exit_ready: false`, `candidate_sha: null`, `claims: {}` — left untouched (no-ledger-edit rule; populating it requires owner artifacts the lane cannot produce).

## Acceptance disposition

| Criterion | Fresh executed evidence this round | Limit |
| --- | --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links fail safely | Vectors 34+1x; real-PG core 116+48 passed 0 skipped; server 50 passed 0 skipped incl. real restart | Deployed email → Entra/Google → UI lifecycle UNVERIFIED |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Adversarial vectors green; wrong-identity/revocation/cancellation negatives on real PostgreSQL at this SHA; shipped OIDC verifier (signature/issuer/audience/expiry, step-up floor) exercised | Deployed provider/UI/signing ceremony UNVERIFIED |
| AC3: internal HITL preserved | #2719 gateway 34 passed; canonical settlement 6 passed; certification instruments 154 passed | Composition-level evidence at this SHA |
| AC4: exact SHA and CI/UAT evidence | Exact head published; default gate exit 0 / strict gate exit 1 reproduced; **hosted #2751 head enumerated RED (9 failing checks)**; no owner UAT artifacts | Hosted CI green at a candidate SHA and deployed whole-path UAT UNVERIFIED — owner-side, not producible in-lane |
| DOD: merged production path, executable tests, canonical authority | 9/9 surfaces ADMISSIBLE; executable positive/negative pack + real-PG legs green; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; no parallel authority | Whole-path certification not established; no closure claim |

## Handoff

BLOCKED on owner certification artifacts, consistent with all prior rounds. Keep `exit_ready: false`, null candidate, empty claims. The release owner must (1) refresh PR #2751 with this tree's code — its hosted head `fc8b692a` is red with 9 failing checks and stale — and (2) supply a green hosted CI run at an exact candidate SHA plus deployed whole-path positive/negative UAT for both Entra and Google (delivered email → provider verification → scoped UI → policy-required exact-effect signing → canonical continuation). Only then populate the ledger and require `--gate` exit 0 plus a fresh required-PG battery at that candidate. Do not weaken the gate, reclassify loopback/provider-test coverage as deployment, or amend the clean vulture ledger. Checked=1, done=0 certified, skipped=0, errors=0 unexpected; next=owner certification artifacts.
