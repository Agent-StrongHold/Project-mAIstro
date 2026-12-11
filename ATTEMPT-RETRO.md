# ATTEMPT-RETRO — issue #2724 lane (L2724)

## What I tried

- Verifier+writer round. Started from an in-progress develop-sync merge (MERGE_HEAD = declared base `f53fbc96120b` = origin/develop tip) with the recurring `ATTEMPT-RETRO.md` cross-lane conflict; resolved it in place by writing back this lane's committed retro (ours side), committed merge `a359246bab`. Incoming side is sibling-lane planning docs only (epic-20/epic-552 slices); verified zero product-code delta vs `HEAD~1` → `MERGE_HEAD` (`git diff --name-only`).
- Read the full dispatch context (issue body, latest comments), prior `result.json`, and the earlier failed `check-1.log` (C901 at `hive-conductor/backend/main.py:213` — already repaired by commit `9608d72475`, not re-treated as evidence).
- Re-ran the whole local battery from scratch at the merged head instead of trusting prior claims: ruff check/format (clean, 8030 files), CI-exact vulture (1196/1196), canonical mypy (1038 files, clean), suite inventory (21 suites match, no note needed — merge added no tests).
- Stood up fresh `pgvector/pgvector:pg18` `maistro-2724-1c7016b9-pg` on 55571, migrated empty→077 via alembic (83 steps), then ran the fail-loud lifecycle pack (`MAISTRO_REQUIRE_PG_LEGS=1`): 136 passed, 0 skipped. Broad regression 1984 passed / 93 skipped / 5 xfailed; certification unit tests 154 passed; Hive invitation lifecycle 43 passed; focused OIDC 37 passed / 1 skipped.
- Recorded the round in `docs/testing/issue-2724-validation-a359246bab.md`; stopped only my issue-specific container (data retained); touched no other lane's containers (`auto-22-slice4-pg` left alone).

## What worked

- Merge resolution and full battery reproduce every prior claim exactly at the merged head: 136/0 PG-OIDC-HTTP lifecycle, 1984/93/5 broad, 43 Hive, 1038-file mypy, 1196/1196 vulture, 21-suite inventory.
- Certification preflight reports ADMISSIBLE at `a359246bab…` with landed=9/9, missing=none; `--gate` still exits 1 by design and `docs/testing/issue-2724-certification-evidence.json` keeps `exit_ready: false`, `candidate_sha: null` — no false certification claim anywhere.
- Claim-integrity fix verified in source: `packages/maistro-core/src/maistro/interactions/oidc.py:336-342` returns the raw signed `sub` (whitespace-distinct subjects stay distinct), `:352` requires `email_verified is True`; regressions in `2724-a10-oidc-claim-integrity.md` cover both.

## What didn't

- The supplied job directory had **no `check-*.log` files** again (only `dispatch-context.json`, `events.jsonl`, `manifest.json`, `prompt.txt`, `state.json`); all deterministic checks were re-executed locally, logs under `/tmp/2724-*-verify.log`.
- Hosted CI at the candidate SHA and deployed email → Entra/Google → scoped UI → policy-required signing → real-PG UAT remain UNVERIFIED: the lane cannot push/PR and no deployed provider/browser environment exists in this environment. This is the only remaining acceptance gap.

## What might work next

- Owner: execute hosted CI and deployed/provider-test-environment whole-path certification at pinned candidate `93d4985fad…` (this head is code-identical), then flip `exit_ready`/pin `candidate_sha` only with that evidence — the strict gate verifies the claim against the tree at that point.
- Keep `ATTEMPT-RETRO.md` conflict resolution convention: each sync writes back the ours-side lane retro; sibling planning docs ride the merge untouched.
- Do not repeat local scanner/ledger rounds — exact vulture/radon/inventory already pass; the residual gap is certification evidence, not code.
