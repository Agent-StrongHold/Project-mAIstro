# ATTEMPT RETRO — lane L2724 (certify external interaction production lifecycle, repair round)

## What I tried
- Salvaged the preserved develop-sync state: resolved the in-progress merge conflict on `ATTEMPT-RETRO.md` (kept this lane's retro, incoming side was the L948 lane's), committed merge of `d24d159c8b` → head `cdb1bb5359`. No work was wiped.
- Diagnosed the 2 long-failing certification tests (`test_code_without_a_shipped_route_stays_inadmissible`, `test_composition_without_pyproject_is_a_limitation`): the composition probe in `scripts/check-external-interaction-certification.py` imported product apps from whatever the venv had installed, leaking 153 real maistro-server routes (`/a2a/tasks/by-idempotency-key/...`) into fabricated repos — a cross-tree evidence leak, so the tool defect, not the tests, was repaired.
- Fixed the probe: it now takes the audited repo root from argv and refuses any app module whose `__file__` resolves outside it (limitation, never evidence); updated probe docstring + "Limits of this evidence" section.
- Fixed the pre-existing `ruff format` drift in `packages/hive-conductor/backend/main.py:83` introduced by this lane's own commit `5486024510` (one blank line).
- Re-executed the battery: certification suite 154 passed (was 152+2F); vectors 34+1x; gateway/invitation/HITL-external 92; parked-pause-guards 7; interactions 65+17sk; AC3 HITL regression 77; real-PG legs (fresh scratch `maistro_cert2724_r3`, PG 18.6, alembic head 077, `MAISTRO_REQUIRE_PG_LEGS=1`) 33 passed/0 skipped, then dropped; gate ADMISSIBLE 9/9 rc0, `--gate` rc1 (correctly refuses the unready closure claim); ledger JSON valid; ruff check/format clean repo-wide except the pre-existing documented C901 on `lifespan`.
- Recorded the round in `docs/testing/issue-2724-current-attempt.md` and the ledger `_comment` (exit_ready stays false, claims stay empty — honest).

## What worked
- Origin-guard probe fix: fabricated-product tests now pass with the real probe; real-repo output byte-identical (ADMISSIBLE 9/9, same A1–A9 evidence lines) because in-tree editable `.pth` origins still pass the guard.
- Real-PG legs ran fail-loud green at the exact documented seam (`MAISTRO_TEST_PG_DSN` + `MAISTRO_REQUIRE_PG_LEGS=1`, 0 skips), evidencing durable invite store + shipped-router continuation at alembic 077.

## What didn't
- AC4 remains unmet: hosted CI/UAT evidence at a pinned candidate SHA cannot be produced here (no GitHub mutations, no provider test bed); `exit_ready`/`candidate_sha`/`claims` stay honestly empty, so the issue cannot be closed this round.
- `ruff check .` retains 1 pre-existing C901 (`packages/hive-conductor/backend/main.py:212` `lifespan` complexity) — documented in earlier retros, not touched.
- No driver `check-*.log` files existed in the job dir; all validation was run locally by hand.

## What might work next
- Trigger hosted CI on the PR head and capture green check-run evidence; deploy an Entra/Google test bed for UAT; then re-pin `candidate_sha` to that head, run the full battery, and flip `exit_ready: true` (merge commit, not squash, to preserve candidate ancestry).
- The two fabricated-product tests now pin the isolation property; if the probe changes again, `TestEvidenceSourceFailures` is the tripwire.
