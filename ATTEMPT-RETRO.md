## What I tried
- Frozen scope: issue #2724 only, exact starting SHA c64f5c7040fe9cd0b84f3bc901eb021a1477f3e6, base 2d35c37280 (merge parent); tree clean at start, all 277 branch commits and prior work preserved. No subagents, no GitHub mutations, no ledger edits.
- Job directory has no check-*.log (dispatch-context.json/events.jsonl/manifest.json/prompt.txt/state.json only) — driver verification unavailable for the thirteenth-plus consecutive round, so everything was re-executed by the worker at the exact head; did not trust prior claims.
- Develop-sync instruction: origin/develop moved 1 commit ahead (b186f8b8f5, #2901); no conflict exists, so the conditional sync did not trigger (same base relationship as the prior accepted round). Recorded as an assumption, did not spiral.
- Re-ran the full reachable battery fresh: certification gate (default ADMISSIBLE landed=9/9 exit 0; --gate exit 1 as designed), ruff check/format, CI-exact vulture 1195=1195, suite inventory 21 suites, doc links, radon/promotion-surface/reachability/execution-lifecycles/durable-table/stale-baselines/provenance (CI-exact argv) — all green.
- Re-executed the real-PG legs the previous round deferred: fresh DB cert2724_c64f5c7 migrated to 077 (container maistro-2724-5b1336-pg, port 55562), MAISTRO_REQUIRE_PG_LEGS=1: invite-store + settlement-replicas 29 passed; OIDC door + HTTP->PG continuation + real-uvicorn SIGKILL restart 11 passed; human-branch independent progression + composition 7 passed.
- AC3: core graph+interactions 2846 passed / 172 skipped / 4 xfailed; hive 'hitl or interaction' 169 passed; internal-HITL-regression pin green in the vectors pack (188 passed, 1 documented xfail).
- Wrote docs/testing/issue-2724-validation-c64f5c7040.md and this retrospective; no tests added, inventory unchanged.
## What worked
- Every locally reachable acceptance surface is now freshly executed green at the exact candidate head, including real-PG legs under MAISTRO_REQUIRE_PG_LEGS=1 (fail-loud, no silent skips).
- All exact-debt gates green with CI's exact arguments — no failing scan exists, so the vulture ledger amendment lane is correctly not triggered.
- Certification gate behaves exactly as designed: ADMISSIBLE (not CERTIFIED), ledger honest (exit_ready=false, candidate_sha=null, claims={}).
## What didn't
- AC4 remains unmet: no owner-supplied hosted CI pinned to a reachable candidate SHA and no deployed email -> Entra AND Google -> scoped UI -> policy-required signing UAT exist anywhere in the captured dispatch (756 comments; newest evidence is the prior round's own retro). This is not manufacturable from a lane that may not push.
- No check-*.log in the job directory again; deterministic driver verification claims remain unavailable.
## What might work next
- Owner supplies candidate-pinned hosted CI and deployed positive/negative lifecycle UAT for both providers at an exact reachable SHA.
- At that candidate: run MAISTRO_REQUIRE_PG_LEGS=1, publish AC-by-AC evidence, set exit_ready/candidate_sha/claims in the ledger, and let scripts/check-external-interaction-certification.py --gate verify the claim without weakening it.
- Do not redispatch scanner/ledger repair without an actual failing scan; do not repeat the real-PG battery again at an unchanged head — it is green at c64f5c7040 and re-running it adds nothing.
- Checked 1; certified 0; skipped 0; unexpected errors 0; BLOCKED on external certification evidence (in 3/3 retros).
