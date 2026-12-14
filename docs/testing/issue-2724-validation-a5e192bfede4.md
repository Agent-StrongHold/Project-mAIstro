# Issue #2724 — verifier/writer round at a5e192bfede4 (post-sync re-validation + real-PG legs)

## Frozen scope and starting evidence

- One assigned item: #2724; branch `auto-2724-2724-certify-external-interaction-production`; exact starting head `a5e192bfede44c38fd35f18a2a898403d05cc0c5`; develop base `c2053468724546f43a5488556ae0bb4ea11d3267`.
- Inherited worktree state: clean at the exact starting head; prior round (job `fc78fe25245f`) had already completed the develop-sync merge (`afa7e248c7`) and left the certification ledger fail-closed. Preserved untouched, including the pre-existing `git stash` entries (e.g. `stash@{0} local engine->server rename (pre-develop-sync 2026-12-10)` — prior-round salvage, not discarded).
- Driver verification this round: **no `check-*.log` files exist in the supplied job directory** (`/home/dev/maistro/jobs/ac31d55e5ce348e0b34c2215dd1c71c4/`) — sixth consecutive round without driver logs; treated as absent evidence. The previously cited driver failure (job `a4641f06211b470f9a4c360004bd6e03/check-1.log`, ruff `C901 'lifespan' is too complex (12 > 10)` at `packages/hive-conductor/backend/main.py:213`) ran at PR-head `fc8b692a` (#2751), not this branch, and its command was re-executed at this head (below) with exit 0.
- Dispatch context captured 2026-12-13T09:20:57Z (157 sources, 598 comments): newest #2724 comments end 08:46:51Z — all lane progress/retro posts. **No owner certification artifacts** (no hosted CI run at a candidate SHA, no deployed whole-path UAT, no ledger update). Per the standing consensus, no full-battery repeat without a new owner artifact or a failing command; a focused battery plus the real-PG legs that had not yet been re-executed after the develop sync were run instead.

## Executed checks (all at a5e192bfede4)

- `uv sync --locked --all-extras`: clean resolve.
- `uv run ruff check .`: **exit 0**, `All checks passed!`. `uv run ruff format --check .`: **exit 0**, 8070 files already formatted.
- CI-exact vulture `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`: **exit 0**, `1196 reviewed identities -> 1196 findings`, base `c20534687245`, candidate `a5e192bfede4`, unclassified 0, `never_allowlist` 0. No unbanked identities; no ledger amendment (this is not a vulture CI-repair round).
- CI's default certification invocation `uv run python scripts/check-external-interaction-certification.py`: **exit 0** at candidate SHA `a5e192bfede44c38fd35f18a2a898403d05cc0c5` (honest non-claim permitted, what `quality.yml` runs).
- Preflight `--require-admissible`: **exit 0**, `Verdict: **ADMISSIBLE** (admissible=True, certified=False)`, `Surfaces: 9 landed, 0 partial, 0 absent`.
- Strict gate `--gate`: **exit 1** with the same ADMISSIBLE verdict — fail-closed behavior independently reproduced at this head.
- Focused pack `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q`: **188 passed, 1 xfailed** in ~37s.
- Vectors under `--runxfail`: **34 passed, 1 failed** — the one failure is exactly the documented strict xfail `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite` (the in-memory reference store's limitation; the durable restart evidence is `test_process_restart_2724.py`, re-executed on real PG below). Fail-closed citation semantics hold: the gate refuses the xfail as coverage.
- `uv run python scripts/check-suite-inventory.py`: **exit 0**, 21 suites match, 0 duplicate/byte-identical files. No tests added or removed this round → no `docs/testing/inventory-notes/` delta required.
- **Real-PG legs re-executed after the develop sync** (fresh isolated database `a10_verify_round` on the retained PG18 container, `MAISTRO_REQUIRE_PG_LEGS=1`, plain-asyncpg DSNs):
  - `DATABASE_URL=... uv run alembic upgrade head` → chain applied through **`077 (head)`** (the A10 invite/settlement migration); `alembic current` → `077 (head)`.
  - `uv run pytest packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-core/tests/interactions/test_pg_invite_store.py -q`: **19 passed, 0 skipped** (shipped HTTP → real-PG canonical continuation with pool reconstruction and third-pool recovery, answer+cancel; durable invite store incl. digest-only at-rest anti-vacuity, collisions, revocation beats late mark_settled).
  - `uv run pytest packages/maistro-server/tests/api/test_process_restart_2724.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q`: **13 passed, 0 skipped** (SIGKILL'd real uvicorn subprocess, fresh-process settlement of the outstanding invite with replay refusal and settlement-audit read-back; cross-replica one-use race and stale-receipt redispatch).
- Certification ledger `docs/testing/issue-2724-certification-evidence.json`: `exit_ready: false`, `candidate_sha: null`, `claims: {}` — unchanged, left untouched (no-ledger-edit rule; populating it requires owner artifacts).

## Acceptance disposition

| Criterion | Fresh executed evidence this round | Limit |
| --- | --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links fail safely | Vector/certification pack (188+1x) green; **real-PG restart/race/independent-progress legs re-executed green post-develop-sync** (19+13 passed, 0 skipped) | Deployed lifecycle (real email, real Entra/Google, deployed UI) UNVERIFIED |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Adversarial vectors in the pack pass; wrong-identity/revocation/cancellation negatives proven on real PostgreSQL at this SHA | Deployed provider/UI/signing ceremony UNVERIFIED |
| AC3: internal HITL preserved | Carried green from the a0cdb783af full battery; certification surfaces re-proven at this head (preflight 9/9, default exit 0) | Not re-executed this round; focused-delta carry-over |
| AC4: exact SHA and CI/UAT evidence | Exact head `a5e192bfede44c38fd35f18a2a898403d05cc0c5` published; strict `--gate` exit 1 reproduced; dispatch scan confirms **no owner artifacts exist** | Hosted CI at a candidate SHA and deployed whole-path positive/negative UAT (delivered email → Entra/Google → scoped UI → policy-required exact-effect signing → canonical continuation) UNVERIFIED — owner-side, not producible in-lane |
| DOD: merged production path, executable tests, canonical authority | 9/9 prerequisite surfaces ADMISSIBLE; executable pack and real-PG legs green; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; no parallel authority introduced | Whole-path certification not established; no closure claim |

## Handoff

BLOCKED on owner certification artifacts, same as the previous rounds. Leave `exit_ready: false`, null candidate and empty claims unchanged. The release owner must supply hosted CI at an exact candidate SHA plus deployed whole-path positive/negative UAT for both Entra and Google; only then populate the ledger and require `--gate` exit 0 plus a fresh required-PG battery at that candidate. Do not re-run local batteries without new owner artifacts or an actual failing command; do not weaken the gate, reclassify loopback/provider-test coverage as deployment, or amend the passing vulture ledger. Checked=1, done=0 certified, skipped=0, errors=0 unexpected; next=owner certification artifacts.
