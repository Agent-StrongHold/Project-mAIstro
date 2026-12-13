# Issue #2724 — repair round at afa7e248c7 (develop-sync completion)

## Frozen scope and starting evidence

- One assigned item: #2724; branch `auto-2724-2724-certify-external-interaction-production`; exact starting head `1268b80c63c8e5230114bc43714f9cf6dc73171e`; develop base `c2053468724546f43a5488556ae0bb4ea11d3267`.
- Inherited worktree state: an **interrupted develop-sync merge** — `MERGE_HEAD` = origin/develop `c205346872` (`Split maistro-bootstrap (#2836)`), one unmerged path (`ATTEMPT-RETRO.md`), all #2836 content (boundary gate script, bootstrap split, inventory note) already staged by the merge. Verified via `git ls-tree MERGE_HEAD` that the #2824 files originate from develop, not from foreign work.
- Prior failing driver check diagnosed: job `a4641f06211b470f9a4c360004bd6e03/check-1.log` records `uv run ruff check` → `C901 'lifespan' is too complex (12 > 10)` at `packages/hive-conductor/backend/main.py:213`, executed at PR-head `fc8b692a5743` (#2751) — a different head from this branch. Re-executed `ruff check .` at the merged head: exit 0, `All checks passed!` — not reproducible here; no refactor justified (a repair must address actual evidence at the candidate head).
- Dispatch context captured 08:35–08:36Z (173 API calls, 147 sources): newest issue comments end 07:24:55Z with agent progress/retro posts only (job 8d3cf failed on provider error after zero checks, per its `result.json`). **No owner certification artifacts** (no hosted CI, no deployed whole-path UAT, no ledger update) appeared. Per the standing consensus, the full battery was not re-run; a focused battery was executed at the merged head.

## Repair performed (this round)

- Resolved `ATTEMPT-RETRO.md` by keeping the L2724 retro primary and appending develop's #2824 salvage retro as a labeled historical appendix (same resolution pattern as `9eabee5180` here and `5bb8cea87f` on develop); committed merge `afa7e248c7`. Nothing discarded; no gate or policy file touched by the resolution.
- Post-merge ledger integrity per the quality-gates rules: `git diff --numstat origin/develop -- quality/` shows only the branch-side `quality/durable-table-retention.json` rows from prior rounds; `quality/vulture-baseline.json` row counts are identical to develop (multiset preserved); `git diff 1268b80c63 afa7e248c7 -- quality/` is empty — the merge introduced no quality changes.

## Fresh executed checks (this round, all at afa7e248c7)

- `uv sync --locked --all-extras`: clean resolve.
- `uv run ruff check .`: **exit 0**, `All checks passed!` (prior driver C901 disproved at this head). `uv run ruff format --check .`: **exit 0**, 8069 files already formatted.
- CI-exact vulture `uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (RATCHET_BASE_REV=origin/develop): **exit 0**, `1196 reviewed identities -> 1196 findings`, baseline base `c20534687245`, candidate `afa7e248c7c7`, unclassified 0. No unbanked identities; no ledger amendment.
- Default certification check `uv run python scripts/check-external-interaction-certification.py`: **exit 0**, `#2724 ADMISSIBLE at afa7e248c7c70dafae20e1b13be39ab5d2740d83: landed=9/9 missing=none` — the honest non-claim remains permitted.
- Strict gate `... --gate`: **exit 1**, `- Verdict: **ADMISSIBLE** (admissible=True, certified=False)`. Fail-closed behavior independently reproduced at the merged head; `quality.yml`'s default (non-gate) invocation is what CI runs.
- Focused pack `uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q`: **188 passed, 1 xfailed** in ~44s (exit 0).
- `uv run python scripts/check-suite-inventory.py`: **exit 0**, 21 suites match the recorded inventory, 0 duplicate/byte-identical test files. No tests added or removed by this round, so no `docs/testing/inventory-notes/` delta is required (develop's #2836 suite additions arrived with the merge and are already covered by the merged baseline).
- Certification ledger `docs/testing/issue-2724-certification-evidence.json`: `exit_ready: false`, `candidate_sha: null`, `claims: {}` — unchanged, an explicit non-claim, left untouched.
- `git status` after the battery: only the two documentation files written for this round.

## Acceptance disposition

| Criterion | Fresh executed evidence this round | Limit |
| --- | --- | --- |
| AC1: no account, independent progress, restart/replay/race, revoked/forwarded links fail safely | Focused vector/certification pack (188+1x) green at `afa7e248c7`; develop sync completed without regression | Deployed lifecycle (real email, real Entra/Google, deployed UI) UNVERIFIED |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious input, cancellation | Adversarial vectors in the pack pass at this SHA | Deployed provider/UI/signing ceremony UNVERIFIED |
| AC3: internal HITL preserved | Carried green from the a0cdb783af full battery; certification surfaces re-proven at the new head (preflight 9/9) | Not re-executed this round; focused-delta carry-over as documented |
| AC4: exact SHA and CI/UAT evidence | Exact merged head `afa7e248c7c70dafae20e1b13be39ab5d2740d83` published; strict `--gate` exit 1 reproduced | Hosted CI at a candidate SHA and deployed whole-path positive/negative UAT (delivered email → Entra/Google → scoped UI → policy-required exact-effect signing → canonical continuation) UNVERIFIED — owner-side |
| DOD: merged production path, executable tests, canonical authority | 9/9 prerequisite surfaces ADMISSIBLE; executable pack green; develop sync completed; no parallel authority introduced | Whole-path certification not established; no closure claim |

## Handoff

BLOCKED on owner certification artifacts, exactly as the previous rounds. Leave `exit_ready: false`, null candidate and empty claims unchanged. The release owner must supply hosted CI at an exact candidate SHA plus deployed whole-path positive/negative UAT for both Entra and Google (delivered email, scoped UI, policy-required exact-effect signing, adversarial refusals); only then populate the ledger and require `--gate` exit 0. Do not re-run local batteries without new owner artifacts or an actual failing command; do not weaken the gate, reclassify loopback/provider-test coverage as deployment, or amend the passing vulture ledger. Checked=1, done=0 certified, skipped=0, errors=0 unexpected; next=owner certification artifacts.
