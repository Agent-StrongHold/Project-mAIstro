# Attempt retrospective — lane L2724, job fe5a32216a4d43f78932a31bd41c1422 (verifier/writer round at 8227771f36)

## What I tried
- Frozen scope: issue #2724 only; head 8227771f368f4ba429c127baf062f018c3cad1b5, base c20534687245 (verified ancestor); clean inherited tree, all prior work/stashes preserved; no pushes or GitHub mutations.
- Driver triage: supplied job dir has NO check-*.log (7th consecutive round) → deterministic-check claim UNVERIFIED; re-ran the battery in-lane.
- Dispatch scan (157 sources, 604 comments, captured 10:45:46Z): newest #2724 comments end 10:00:57Z, all lane records; no owner artifacts. NEW: enumerated the frozen hosted check-runs — PR #2751 (lane PR, head fc8b692a, an ancestor of this tree) is RED with 9 failing checks (Coverage gate, Quality gate, Ruff, Route permissions, Enumeration coverage, coverage, test, lint-and-type-check, exact-debt-ledger); the green hosted runs (#2836/#2841/#2804/#2799) belong to unrelated PRs whose heads are not ancestors of this tree. No deployed UAT anywhere.
- Re-executed at this exact head: ruff check + format --check (exit 0, 8071 files); CI-exact vulture (exit 0, 1196=1196, unclassified 0); default certification gate (exit 0, ADMISSIBLE 9/9, certified=False); --require-admissible (exit 0); strict --gate (exit 1, fail-closed reproduced); vectors 34+1x; instruments 154; canonical settlement 6; #2719 gateway 34; suite inventory exit 0 (21 suites).
- Real-PG legs re-executed at this head on the retained PG18 container maistro-2724-fe241628-pg :55560 (asyncpg-verified alembic_version=077, MAISTRO_REQUIRE_PG_LEGS=1): core tests/interactions 116 passed 0 skipped; core PG pack 48 passed 0 skipped; server pack 50 passed 0 skipped incl. real SIGKILL uvicorn restart → fresh-process settlement + replay refusal.
- Delta proof: git diff --stat bc868b65c2..HEAD = ATTEMPT-RETRO.md only (docs-only), so prior battery carry-over is valid; everything still re-executed.
- Wrote docs/testing/issue-2724-validation-8227771f36.md and prepended the round record to docs/testing/issue-2724-current-attempt.md; ledger left untouched (exit_ready=false, candidate_sha=null, claims={}); no vulture amendment (clean); no tests added/removed → no inventory delta.

## What worked
- All local instruments green at the exact head: lint/format/vulture/inventory clean; gate fail-closed semantics hold; 254 real-PG test passes across the durable seams (116+48+50, 0 skipped).
- The hosted-run enumeration converts AC4 from "no hosted CI seen" to the sharper, evidenced statement: the only candidate-capable hosted run (#2751 head) is red AND stale; all green runs are non-candidates (heads not ancestors of this tree).

## What didn't
- AC4 remains unmet: no green hosted CI at a candidate SHA and no deployed Entra/Google whole-path UAT exists in any evidence source reachable from this lane; the lane may not push, so it cannot create either. Strict --gate correctly refuses to certify (exit 1).
- Driver evidence absent again: no check-*.log in the job dir, so the driver's claim stays unverifiable (documented, not assumed).

## What might work next
- Release owner: refresh PR #2751 with this tree's code (its hosted head fc8b692a is red/stale), obtain a green hosted CI run at an exact candidate SHA, and run deployed whole-path positive/negative UAT for both providers (delivered email → verification → scoped UI → policy-required exact-effect signing → canonical continuation).
- Only then populate docs/testing/issue-2724-certification-evidence.json (exit_ready/candidate_sha/claims) and require --gate exit 0 plus a fresh required-PG battery at that candidate. Do not weaken the gate or reclassify provider-test coverage as deployment.
