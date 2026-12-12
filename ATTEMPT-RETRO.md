# ATTEMPT-RETRO — issue #2724 lane, verifier/writer round at `3fc8146f91` (job `d04b065a`)

## What I tried
- Snapshot: sole frozen item #2724 at exact HEAD `3fc8146f91986d145d13b12378127c2e4fa6ae9a`, base `c1ebe17811a9` confirmed ancestor; prior tested SHA `d0b8d661` confirmed ancestor with docs-only delta (`git diff --stat` shows only ATTEMPT-RETRO.md + docs/testing/issue-2724-current-attempt.md). Tree clean, prior work preserved.
- Read job `dispatch-context.json`, issue ACs, prior result.json, all three prior retros, certification gate script + ledger (`docs/testing/issue-2724-certification-evidence.json`, `exit_ready:false`), CI step `.github/workflows/quality.yml:2600` (no-arg invocation).
- Driver verification again unavailable: job dir has **no `check-*.log`** (9th round) — so ran the focused battery in-lane: ruff check/format, CI-exact vulture (1196→1196), suite inventory (21 ok), certification preflight/no-arg/strict gates, certification+vectors (188+1x), OIDC-verifier/canonical-settlement/principal-seam (50), internal HITL (90), `mypy --strict packages/maistro-core/src` (919 files), real-PG core pack (31, alembic 077 head) and real-PG server pack (49) on the retained container `maistro-2724-fe241628-pg` (stopped after use, data preserved).
- Updated only `docs/testing/issue-2724-current-attempt.md` (new top section) and this retro; no product/test/ledger changes.

## What worked
- Every locally executable gate is green at this exact SHA: static gates exit 0; preflight ADMISSIBLE 9/9; CI-exact no-arg gate step exit 0; strict `--gate` **exit 1 fail-closed** as designed; all test packs pass with zero PG skips. Evidence table with commands and outcomes is in `docs/testing/issue-2724-current-attempt.md`.
- Caught two measurement traps myself: (1) `$?` after a pipe reports `tail`'s status — strict `--gate` re-measured with redirection stands at exit 1; (2) mypy without CI's `--all-extras` fails on `maistro_bootstrap.cli` import-not-found (`packages/maistro-core/src/maistro/cli/_install.py:20`) — an environment gap, not a defect; clean (exit 0, 919 files) after `uv sync --locked --all-extras`.

## What didn't
- AC4 remains unprovable from this lane: hosted CI at a pinned candidate SHA requires pushing (prohibited), and deployed Entra/Google whole-path UAT requires a deployed provider test bed this lane does not have. Nothing changed in the issue/dispatch to alter that (no hosted CI/UAT artifacts in the supplied evidence).

## What might work next
- Owner/release-operator action only: pin/publish a candidate SHA, obtain hosted CI at that exact SHA, execute deployed Entra AND Google whole-path UAT (delivered email, scoped UI, required signing, real process restart, negative security probes), then set `exit_ready:true` with `candidate_sha` + claims and let the strict gate verify the claim against the tree. Until then, do not repeat unchanged local-only rounds; a future in-lane round is useful only to re-pin evidence at a new head or after an owner-side artifact lands.
