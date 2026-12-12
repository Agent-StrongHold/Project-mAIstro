# ATTEMPT-RETRO — issue #2724 lane (auto-2724-2724-certify-external-interaction-production), develop-sync verification round

## What I tried
- Snapshot first: starting head `b3112c71be`, supplied develop base `c1ebe17811`; found `origin/develop` had advanced exactly 1 commit (#2804, RSI activation/containment contract) — the named base — so merged it (`6af71460e7`). Sole conflict: shared root `ATTEMPT-RETRO.md`; resolved to the lane's own retro per prior-round precedent (both blobs preserved in history at `b3112c71be`/`c1ebe17811`).
- Verified ledger integrity post-merge: `git diff --numstat origin/develop -- quality/` → `24 0 durable-table-retention.json` (nothing lost).
- Ran the full battery at `6af71460e7`: ruff check/format, check-promotion-surface.py (RSI boundary repair holds), CI-exact vulture 1196→1196, check-suite-inventory.py (21 suites/41339 nodes), check-merge-markers.py, AGENTS.md mypy battery (1039 files clean), certification preflight + strict gate.
- Ran focused packs: core OIDC/principal/canonical 50; server composition/gateway 39; certification+vectors 188/1x; `-k hitl` 90; develop's new `test_rsi_activation_contract.py` 29 (merge insurance).
- Real-PG18: restarted prior lane's stopped container `maistro-2724-fe241628-pg` (port 55550, creds from container env), `alembic current` = `077 (head)`, ran mandatory-leg packs with `MAISTRO_REQUIRE_PG_LEGS=1` (31 core + 10 server, zero skips), stopped container, data retained.
- Wrote `docs/testing/issue-2724-validation-6af71460e7.md`, prepended this round to `docs/testing/issue-2724-current-attempt.md`, no product/test/ledger edits beyond the merge.

## What worked
- Develop sync clean except ATTEMPT-RETRO.md; no quality-ledger row lost; inventory consistent (develop's 48 new RSI nodes carry their own note).
- All gates green at merged head: promotion surface ok (OIDC-settings repair `2f555c98d8` survives develop's `maistro_rsi` changes), vulture `unclassified: 0` (ledger-amendment exception NOT triggered), mypy "Success: no issues found in 1039 source files".
- Certification preflight exit 0: `ADMISSIBLE`, landed=9/9, missing=none, at `6af71460e7203c3ac3eb079f4a1a30c40ffae7a2`.
- Real-PG mandatory legs: 31+10 passed, zero skipped — restart reconstruction, one-use race, revocation, settlement replicas, both human-branch progress parameters, HTTP continuation, shipped-verify OIDC door over real loopback JWKS.
- DSN pitfall documented: `MAISTRO_TEST_PG_DSN` feeds raw asyncpg → must be plain `postgresql://`; `+asyncpg` form errored with `invalid DSN: scheme ... got 'postgresql+asyncpg'` (environment misuse, not a defect).

## What didn't
- Strict gate: `uv run python scripts/check-external-interaction-certification.py --gate` → exit 1, `#2724 ADMISSIBLE at 6af71460e7…: landed=9/9 missing=none` — fail-closed by design while ledger retains `exit_ready: false`, `candidate_sha: null`. AC4 (hosted CI at pinned candidate + deployed Entra/Google UAT: email, scoped UI, exact-payload signing, graph continuation) is owner-side and unclaimable by a no-push lane.
- This round's job directory (`48cfe7cf…`) again has **no `check-*.log` files** — driver evidence missing for the 6th consecutive round; all validation was executed in-lane.
- 5 prior no-artifact cycles: their cause was not the approach but repeated provider quota death before commit; this round committed early and incrementally to break that pattern.

## What might work next
- Authorized release operator: pin a candidate, obtain hosted CI at that exact SHA and deployed whole-path Entra AND Google UAT (delivered email, scoped UI, policy-required exact-payload signing, graph continuation, adversarial/restart/cancellation cases); repair only failures observed there; then set `exit_ready`/`candidate_sha` with authentic evidence — the gate verifies the claim against the tree.
- Drivers: actually emit `check-*.log` into the job directory; six rounds of "no driver pass inferred" is a recurring dispatch defect, not a code one.
- If a future develop sync recurs, expect the same ATTEMPT-RETRO.md cross-lane conflict; resolve to the lane's own retro as done here.
- Progress: checked=1, done=1 (sync + full revalidation), skipped=0, errors=0 repairable defects; next=owner-hosted CI/UAT. Verdict BLOCKED; no push/merge/GitHub mutations performed.
