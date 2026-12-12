# Attempt retro — L2724 round at `9ab1da272e` (job 2aa23b69e0d446fdaeb74ac92c35cca8)

## What I tried
- Snapshot: single item — re-validate issue #2724 acceptance at HEAD `9ab1da272e83fcca0176aa804a223c03020ef860` without trusting prior claims.
- Read job dir: **no `check-*.log`** (11th round); read prior result.json (BLOCKED, end head = my start head).
- Extracted issue AC1-AC4/DOD from dispatch-context.json (sources[0]).
- Re-executed full battery: `ruff check .`, `ruff format --check .`, CI-exact vulture (exit 0 captured without pipe), 188+1xf vectors, required-PG core 31 / server 50 (zero skipped, incl. SIGKILL restart), 90 HITL, 50 OIDC/seam/canonical, suite inventory, preflight `--require-admissible`, `--gate` (fail-closed), `alembic current` (077), develop-drift check.
- Restarted retained PG container `maistro-2724-fe241628-pg` (port remapped 55558→55559); stopped after validation, data preserved.
- Updated `docs/testing/issue-2724-current-attempt.md` with this round's evidence section; no code/test/ledger changes (vulture clean 1196=1196, inventory unchanged → no delta note needed).

## What worked
- Every locally executable gate green at the tested HEAD: preflight **ADMISSIBLE at 9ab1da272e, landed=9/9**; gate exits 1 by design (`scripts/check-external-interaction-certification.py:537`, verdict != CERTIFIED, ledger `exit_ready:false`).
- All prior measurements reproduced exactly (188+1xf, 31, 50, 90, 50, 1196=1196, 21 suites) — prior claims were true.
- No develop drift: `origin/develop` = c1ebe17811, ancestor of HEAD.

## What didn't
- AC4/DOD remain **UNVERIFIED by design**: publishing exact-SHA hosted CI and deployed Entra AND Google whole-path UAT require push/hosted CI/deployment — prohibited for in-lane workers. No driver `check-*.log` again, so driver-side verification stays unavailable.

## What might work next
- Authorized release operator only: publish/pin candidate SHA `9ab1da272e83fcca0176aa804a223c03020ef860`, obtain hosted CI at that exact SHA, execute deployed Entra AND Google UAT (delivered email, scoped UI, exact-payload signing, restart, revocation/forwarding), then set `exit_ready` per the gate contract and re-run `scripts/check-external-interaction-certification.py --gate` (must exit 0).
- Stop dispatching unchanged in-lane repair rounds: no in-scope defect exists; supply `check-*.log` or concrete failing evidence to change the disposition.
