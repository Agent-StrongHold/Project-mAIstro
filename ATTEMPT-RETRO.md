## What I tried
- Frozen scope: issue #2724 only, starting HEAD `6ac56ee09159a9a306f1876e1a84e364c883d82a`, base `c1ebe17811a90545f90de14710878cd3246d88a4`; no remote mutations (read-only fetch for drift check only).
- Inspected `git log -20`, `git status/diff` (clean tree, nothing to salvage), prior result.json (previous job died on 429 quota before doing any work), issue body + 503 comments in dispatch-context.json.
- Confirmed 13th round with no driver `check-*.log`; verified `git diff 63b80d24da..HEAD` is docs-only, so code is identical to the prior fully-validated SHA.
- Re-ran focused fast battery at HEAD (all `uv run`): ruff check, ruff format --check, check-suite-inventory, CI-exact vulture (1196=1196), certification+vectors pytest (188+1x), OIDC/seam/canonical pytest (50), server composition/gateway pytest (39), HITL pytest -k hitl (90), certification preflight `--require-admissible` (ADMISSIBLE 9/9), `--gate` (fail-closed exit 1), `git diff --check`.
- Updated `docs/testing/issue-2724-current-attempt.md` with this round's evidence section; wrote this retro. No test additions → no inventory delta note required.

## What worked
- All locally executable gates green at HEAD: ruff/format/inventory clean, vulture CI-exact 1196=1196 exit 0, 188 passed + 1 xfailed vectors, 50 + 39 interaction suites, 90 HITL (AC3), preflight ADMISSIBLE 9/9 missing=none, `--gate` fail-closed exit 1 as designed.
- `origin/develop` still equals base `c1ebe17811` — zero drift, no sync merge needed.
- HEAD is only docs-commits ahead of `63b80d24da`, whose real-PG 31+50 zero-skipped (incl. SIGKILL restart) evidence stands as latest PG proof.

## What didn't
- AC4/DOD cannot be closed in-lane: exact-SHA hosted CI and deployed Entra AND Google whole-path UAT require push/hosted CI/deployment, which are hard-prohibited for workers. `--gate` exits 1 (fail-closed, no certification claim evidence) — correct behavior, not a defect.
- Job directory has no `check-*.log`, so driver verification is UNVERIFIED for the 13th consecutive round.
- No new failing evidence was supplied; nothing to repair. Prior historical failure (C901 lifespan >10 in Hive main.py) does not reproduce on fresh ruff.

## What might work next
- Authorized release operator only: obtain hosted CI at pinned candidate SHA `6ac56ee09159a9a306f1876e1a84e364c883d82a` (or successor), execute deployed Entra AND Google whole-path UAT (delivered email, scoped UI, required exact-payload signing, restart, revocation/forwarding), then record the certification claim and verify `check-external-interaction-certification.py --gate` exits 0.
- If a driver round supplies `check-*.log` evidence, verify those logs first before any further local re-runs.
- Progress: checked=1, done=1 focused round, skipped=0, errors=0 unexpected; verdict BLOCKED (worker-requested: release evidence unavailable in-lane).
