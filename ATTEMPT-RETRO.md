# ATTEMPT-RETRO — issue #2724 lane (auto-2724-2724-certify-external-interaction-production), verifier/writer round at 56df01b837

## What I tried
- Snapshot first: sole frozen item #2724 at exact head `56df01b837faf0dbe8f5b6a925baab17ace9fb48`, supplied base `c1ebe17811` already an ancestor (no sync). Tree clean; prior implementation preserved.
- Read the issue body, ledger `docs/testing/issue-2724-certification-evidence.json` and gate `scripts/check-external-interaction-certification.py`; extracted CI-exact gate commands from `.github/workflows/quality.yml`/`vulture-ratchet.yml` before running anything.
- New evidence this round: read hosted CI check-runs at draft PR #2751 head `fc8b692a5743` (an ancestor of this head) from the frozen dispatch snapshot — 9 `failure` checks recorded 2026-12-11T12:50–13:14Z.
- Re-executed, in-lane at the exact SHA (driver again emitted no `check-*.log`): ruff check/format; CI-exact vulture (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'`) 1196->1196; check_enumerations.py; check-route-permissions.py (43 declared, 0 undeclared); full mypy battery (1039 files clean); check-suite-inventory.py (21/21); check-promotion-surface.py; check-merge-markers.py; certification preflight (ADMISSIBLE landed=9/9 at this SHA) + `--require-admissible` + strict `--gate` (exit 1, designed fail-closed).
- Meaningful tests re-executed: certification+vectors 188 passed/1 xfailed; OIDC verifier + canonical settlement + composition + OIDC door 52 passed/1 skipped; hive-conductor `-k hitl` 90 passed (AC3).
- Real PG18: restarted retained container `maistro-2724-fe241628-pg` (port mapping now 127.0.0.1:55551, data retained), `alembic current` = `077 (head)`; with `MAISTRO_REQUIRE_PG_LEGS=1` core pack 31 passed / 0 skipped and server pack (HTTP continuation + shipped-verify OIDC door over real loopback JWKS) 10 passed / 0 skipped; container stopped afterward.
- Wrote `docs/testing/issue-2724-validation-56df01b837.md`, prepended this round to `docs/testing/issue-2724-current-attempt.md`, rewrote this retro; committed all locally. No product/test/ledger/grant edits.

## What worked
- Every locally executable gate and test passes at the exact head: preflight ADMISSIBLE 9/9; vulture 1196=1196 unclassified 0; mypy 1039 files clean; 188+1x vectors; 90 HITL; real-PG legs 31+10 with 0 skipped (restart reconstruction, one-use race, revocation, human-branch progress, HTTP continuation, real-JWKS door).
- Hosted redness at PR head `fc8b692a5743` is stale relative to this head for the five gates reproduced locally (Ruff, exact-debt-ledger/vulture, enumeration, route permissions, mypy) — local runs are CI-exact, commands grepped from the workflows first.
- The ledger's fail-closed posture is intact and honest: `exit_ready: false`, `candidate_sha: null`, `claims: {}`; strict gate exit 1 is by design, not a defect.

## What didn't
- AC4 remains unprovable from this lane: no hosted CI exists at `56df01b837` (no push permitted), no deployed Entra AND Google whole-path UAT (delivered email, scoped UI, policy-required exact-payload signing, deployed restart) exists anywhere in the evidence; the ledger claim therefore cannot be made and `--gate` stays exit 1.
- 7th consecutive round with no driver `check-*.log` files — driver verification unavailable every time; job directory holds only dispatch-context.json/manifest/events.jsonl/prompt.txt/state.json.
- `Coverage gate`, `Quality gate`, `test`, `coverage (root gates tree)` failures at the PR head were not reproduced locally in this focused round (full-tree coverage/test battery out of scope); their current-head status is UNVERIFIED, only their five statically reproducible siblings were cleared.

## What might work next
- Authorized release operator: pin a candidate SHA, obtain hosted CI at that exact SHA, and run deployed whole-path Entra AND Google UAT (email delivery, scoped UI, signing, restart/replay/race, security negatives, cancellation); repair any real hosted failures; only then flip `exit_ready` with `candidate_sha` and let the gate verify the claim against the tree.
- Driver: emit actual `check-*.log` files into the job directory before dispatch so verifier rounds do not start from zero evidence.
- Future worker: the in-tree work is done and validated; do not repeat broad batteries to chase the owner-side release prerequisite — verify the static battery + PG legs cheaply and re-report BLOCKED on AC4 unless the operator evidence appears.
- Progress: checked=1, done=1 (full revalidation + round recorded), skipped=0, errors=0; verdict BLOCKED. No push, merge, issue closure or GitHub mutation.
