## What I tried
- Frozen scope: issue #2724 only, starting HEAD `63b80d24da4d9e81706f5485877b3697d67d259e`, base `c1ebe17811a90545f90de14710878cd3246d88a4`; no remote mutations.
- Inspected `git log --oneline -20`, `git diff --stat`, `git status --short`, previous retro, and supplied dispatch issue body. Starting tree clean; prior implementations retained.
- Assigned job `d0e7090963f54714989784edf7af9ace` contains no `check-*.log`; driver verification unavailable.
- Bounded file scope: existing certification script/ledger/runbook/current-attempt evidence, referenced ADRs, existing external-interaction/HITL tests, CI vulture workflow, and this retro. No new feature or speculative scanner repairs.
- Updated only `docs/testing/issue-2724-current-attempt.md` and this retro; retained all existing implementation. No test additions, so no inventory delta note required.

## What worked
- Prior attempts left durable commits and executable validation; no salvage patch needed because there is no uncommitted work.
- Assigned CI-exact `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exits 0: 1196 reviewed identities / 1196 findings, unclassified 0. No ledger amendment justified.
- Read supplied prior result (BLOCKED) and original failing log: C901, "`lifespan` is too complex (12 > 10)" at `packages/hive-conductor/backend/main.py:213`; fresh `uv run ruff check .` passes, so the old failure is not current.
- `uv run ruff format --check .` passes (8048 files). Core OIDC/canonical/principal tests: 50 passed; server composition/gateway tests: 39 passed.
- Preflight `--require-admissible` exits 0 (9/9); strict `--gate` exits 1, `ADMISSIBLE`, `certified=False`, confirming no certification claim.
- Read accepted ADRs 081426-1f7c, 082826-d9f5, 090726-9a4e and proposed ADR-120826-b7f4; inspected startup, router assurance, canonical forwarding and test limitations. OIDC authentication is not exact-payload signing.
- Fresh `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -x -q`: 188 passed, 1 xfailed (not certification evidence).
- Fresh `uv run pytest packages/hive-conductor/backend/tests -k hitl -x -q`: 90 passed. `uv run python scripts/check-suite-inventory.py`: 21 suites match, no duplicates; `git diff --check`: exit 0.

## What didn't
- Prior rounds repeatedly ended `BLOCKED`: exact-SHA hosted CI and deployed provider UAT were unavailable, not an identified local code failure. This round again has no supplied driver `check-*.log`.
- Strict gate returns exit 1 with "Verdict: **ADMISSIBLE** (admissible=True, certified=False)"; ledger `exit_ready:false`, `candidate_sha:null`, `claims:{}` honestly remain unchanged.
- PG restart/replica/independent-progress tests were not re-run in this bounded round; historical results are not fresh proof. Deployed email/UI, exact-payload signing and both live providers remain UNVERIFIED.
- One intermediate edit failed with "Could not find the exact text in ATTEMPT-RETRO.md." Read the file and corrected the match; no content lost.

## What might work next
- Authorized release operator: publish/pin a candidate, obtain hosted CI at that exact SHA, execute deployed Entra AND Google whole-path UAT, then verify the existing claim gate with `--gate` exiting 0.
- Supply concrete new failing evidence or missing release artifacts before another repair round. Do not repeat a full local battery to resolve an external evidence dependency.
- Progress: checked=1, done=1 focused assessment, skipped=0 issues, errors=0 unexpected validation failures; verdict BLOCKED.
