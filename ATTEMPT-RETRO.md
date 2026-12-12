# ATTEMPT-RETRO — issue #2724 verifier/writer round at head `08eb0fab7f` (job 45275d95)

## What I tried
- Inspected job dir: **no driver check-*.log** (`checks: []`), so ran the whole battery fresh in-lane at lane head `08eb0fab7f45` (develop `5eb655390f` merged in, carrying the committed C901 `lifespan` refactor `719f5f8452`).
- Static gates with CI-exact arguments: `ruff check .`, `ruff format --check .`, `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'`, `check-radon-baseline.py`, `check-route-permissions.py`, `check-reachability.py`, `check-promotion-surface.py`, `check_direct_effects.py`, `check_enumerations.py`, `check-suite-inventory.py`, `mypy --strict packages/maistro-core/src` (after `uv sync --locked --all-extras`).
- Certification gate: preflight report, `--require-admissible`, `--gate` (exit codes captured via direct redirection after a `| tail` pipe was found to report tail's status).
- Real-PG battery: restarted retained container `maistro-2724-fe241628-pg` (port moved to 55560), `alembic current` = `077 (head)`, ran pack/vectors/PG-legs/interactions/gateway/HITL/durable-runs suites with `MAISTRO_REQUIRE_PG_LEGS=1`.
- Wrote `docs/testing/issue-2724-validation-08eb0fab7f45.md`, prepended the round to `docs/testing/issue-2724-current-attempt.md`; no code, test, or ledger edits (vulture 1196=1196, nothing eliminated).

## What worked
- All static gates exit 0; the historical C901 (`job a4641f06 check-1.log`, head `fc8b692a5743`) does **not** reproduce at this head — the committed refactor holds after the develop merge.
- mypy --strict: "Success: no issues found in 919 source files" (the one `maistro_bootstrap.cli` import-not-found vanished after CI-exact `--all-extras` sync — environment artifact).
- Preflight **ADMISSIBLE 9/9** at this exact SHA; `--gate` fail-closed exit 1 with honest ledger (`exit_ready: false`).
- Battery green with zero skipped PG legs: pack 154; vectors 34 + 1 documented strict xfail; PG legs 23; interactions 116; gateway/door 47; HITL 79+179; durable-runs/seam 99. Acceptance AC1/AC2 map to named, executed vectors; AC3 HITL regression green; AC4 exact SHA recorded, hosted CI/UAT remains owner-side BLOCKED.

## What didn't
- First PG-leg run errored 16 setups with `pg_pool = None`: shell pitfall — `export DATABASE_URL=... MAISTRO_TEST_PG_DSN="$DATABASE_URL"` expands the *old* (empty) value in one command; fix is exporting the DSN directly. Recorded in the validation note.
- First `--gate` run printed `GATE-EXIT=0` because `$?` was read after a `| tail` pipe; re-run with redirection showed the true fail-closed exit 1.

## What might work next
- Owner side only: supply hosted CI and deployed UAT evidence for the exact candidate SHA, then re-pin `docs/testing/issue-2724-certification-evidence.json` (`exit_ready`, `candidate_sha`) at the merge commit and flip the gate; no local work can finish AC4.
- Keep the lane branch a merge-commit merge into develop so the tested SHA stays reachable (per `check-external-interaction-certification.py` history rule).
- Re-run this battery at any new head before any closure claim; the vectors file's gate-citation rule makes renamed/xfail-added nodes fail closed.
