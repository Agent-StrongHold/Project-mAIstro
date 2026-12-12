## What I tried
- Froze scope to issue #2724 at clean start head `d21dac3329`; base supplied `7375160644a`. Job dir again had **no `check-*.log` files** (4th consecutive round) — ran every check myself instead of trusting prior claims.
- `git fetch origin`: `origin/develop` = `7375160644a`, 1 commit ahead of branch. Merged it as `571e491cca`; the only conflict was the recurring cross-lane `ATTEMPT-RETRO.md` clash, resolved by writing back this lane's committed retro (no work discarded; both versions in history). Merge delta is docs-only (epic-878 slices); `git diff 93d4985fad 571e491cca` over `packages/`, `alembic/`, `scripts/`, `.github/`, all tests = **empty**.
- Full battery at `571e491cca`: ruff check/format, CI-exact vulture, mypy (7 packages), suite inventory, backlog consistency; fresh PG18 container `maistro-2724-c1d8-pg` + `alembic upgrade head` (empty→077); real-PG pack (136), certification+vectors (188+1x), HITL pack (43); certification preflight and strict `--gate`.
- Appended this round's evidence to `docs/testing/issue-2724-validation-a359246bab.md`. No product/test/ledger/grant edits; no GitHub mutations.

## What worked
- All locally executable gates green at the merged head: ruff (8032 files), vulture 1196=1196 unclassified=0, mypy 1038 files clean, inventory 21/21, backlog OK.
- Real-PG pack **136 passed, 0 skipped** (43.6s) with real RSA/JWKS over loopback HTTP; vectors **188 passed, 1 xfailed**; HITL **43 passed**. Preflight exit 0: ADMISSIBLE, landed=9/9.
- Claim-integrity seam re-verified: `oidc.py::_subject` returns raw signed `sub`; `_email_policy` requires `email_verified is True`.
- Strict gate reproduced exit 1: `Verdict: **ADMISSIBLE** (admissible=True, certified=False)` — fail-closed by design, not a regression.

## What didn't
- `scripts/check-external-interaction-certification.py --gate` exits 1 exactly as in all prior rounds. The certification ledger stays `exit_ready: false, candidate_sha: null` because AC4 (and deployed portions of AC1/AC2) require hosted CI + whole-path deployed/provider-test-environment evidence (email, Entra/Google, scoped UI, exact-payload signing, real process restart) that only an authorized owner can produce. No local defect was reproduced, so any code "repair" would be speculative/cosmetic — prohibited.

## What might work next
- Authorized owner: run hosted CI and whole-path deployed/provider-test-environment certification at the pinned candidate `93d4985fad` (or a successor), publish evidence, and only then flip `issue-2724-certification-evidence.json` claims.
- If that evidence exposes failures, repair against the actual failures and re-run this battery before changing claims. Keep the ledger fail-closed meanwhile.
- Do not dispatch another unchanged local-only validation round expecting it to establish hosted/deployed acceptance facts (now confirmed across 4 rounds with identical results).
- checked=1 issue, done=1 verification round (+1 develop docs sync), skipped=0, errors=0; next=owner-provided CI/UAT evidence.
