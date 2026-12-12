# ATTEMPT-RETRO — issue #2724 lane (auto-2724-2724-certify-external-interaction-production), verifier/writer round at d34a5ca4c2

## What I tried
- Snapshot: sole frozen item #2724 at exact HEAD `d34a5ca4c2b9dead1c875426e9da272c98262426`, base `c1ebe17811a9` confirmed ancestor; tree clean; prior commits preserved.
- Read job dispatch-context.json (75 sources), issue body/ACs, certification ledger `docs/testing/issue-2724-certification-evidence.json` (`exit_ready: false`, `candidate_sha: null`, `claims: {}`), gate `scripts/check-external-interaction-certification.py`, CI step `.github/workflows/quality.yml:2601`.
- Job dir had **no `check-*.log`** (8th round) → ran the whole battery in-lane: ruff check/format (pass, 8045 files); suite inventory 21/21; CI-exact vulture `packages/*/src --min-confidence 60 --exclude '*/third_party/*'` 1196→1196, unclassified 0; preflight `--require-admissible` exit 0 (ADMISSIBLE 9/9 at this SHA); CI-exact no-arg gate step exit 0; strict `--gate` exit 1 (designed fail-closed); vectors 188+1x; HITL `-k hitl` 90; core 50; server 46+1skip; real PG18 (retained container `maistro-2724-fe241628-pg`, port 55554, alembic `077 (head)`, no-op upgrade) core 31/0-skip, server 10/0-skip with `MAISTRO_REQUIRE_PG_LEGS=1`; container stopped, data preserved.
- Wrote `docs/testing/issue-2724-validation-d34a5ca4c2.md`, prepended the round section to `docs/testing/issue-2724-current-attempt.md` (noting the prior round skipped it), rewrote this retro; committed all three. No test nodes changed → no inventory delta note needed.

## What worked
- Every locally executable gate and test pack is green at the exact SHA — identical counts to prior rounds (188+1x, 90, 50, 46+1, 31+10, 0 skipped), so the tree has not regressed since `4acf92d0f7`.
- `git ls-remote origin develop` still `c1ebe17811a9` — no drift, no merge needed (verified, not assumed).
- CI's exact A10 step (no args) passes locally at this tree; strict gate fail-closed exactly per ledger spec.
- Retained PG reuse worked with image-default user (`POSTGRES_USER` unset → `postgres`) and observed mapped port 55554.

## What didn't
- AC4 remains unprovable from this lane: no hosted CI exists at any pinned candidate SHA (pushing is prohibited) and no deployed Entra/Google whole-path UAT exists. Strict `--gate` exits 1: `#2724 ADMISSIBLE at d34a5ca4c2…: landed=9/9 missing=none` while the ledger stays fail-closed — by design, not a defect. Driver again supplied no `check-*.log`, so "driver checks executed" stays unverified.
- Alembic initially errored: `ConfigError: No database configured` — needs `DATABASE_URL`, not only `MAISTRO_TEST_PG_DSN`. Corrected; not a product defect.

## What might work next
- Owner/release-operator action only: pin/publish a candidate SHA, obtain hosted CI at that exact SHA, run deployed Entra AND Google whole-path UAT (delivered email, scoped UI, policy-required signing, real process restart, security negatives, canonical continuation). Repair concrete failures there; only then flip the ledger with a fresh battery at the pinned SHA.
- In-lane: do not repeat unchanged local-only rounds; nothing locally executable remains unproven. If a future round gets driver `check-*.log` files, diff them against this note instead of re-running everything.
