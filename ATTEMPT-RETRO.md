## What I tried
- Frozen scope: issue #2724 only, exact head `a2c34bdae0` (clean, = assigned start), base `b186f8b8f5` verified ancestor via merge `1fd78e3cd4`. Strategy change vs. cycles 20-26: no re-pinning or re-deriving provenance (already committed); this round independently re-executed every acceptance check instead of trusting prior claims.
- Ran the full battery fresh: certification gate default (ADMISSIBLE 9/9, exit 0) + strict `--gate` (exit 1 as designed); ruff check/format; CI-exact vulture 1195=1195; mypy clean (1051 files); suite inventory 21 ok; radon/promotion/reachability/execution-lifecycles/durable-tables/stale-baselines/provenance-verify/doc-links all OK.
- Re-executed tests at the head: vectors+certification 188 passed/1 xfailed; real-PG legs `MAISTRO_REQUIRE_PG_LEGS=1` on a container freshly migrated 0→077 (`DATABASE_URL=… alembic upgrade head`): 42 passed + 167 shipped-door suites + migration chain 18; AC3: core graph/interactions/server api 3671 + hive hitl 169.
- Read-only external-evidence audit of dispatch-context.json (captured 2026-12-15T17:42Z): all 765 issue comments are lane retros; PR #2751 draft, mergeable_state dirty, head `00bb5399dd54` ≠ candidate, Coverage gate RED.
- Wrote `docs/testing/issue-2724-validation-a2c34bdae0.md`, prepended round entry to `docs/testing/issue-2724-current-attempt.md`, committed all three docs.

## What worked
- Everything locally reachable is green at the exact candidate head, executed this round: certification composition preflight, all local quality gates, and every AC1/AC2/AC3 test node including real-PG adversarial legs (shipped HTTP → real-PG continuation, shipped OIDC verifier over real loopback JWKS, SIGKILL'd real uvicorn restart, durable invite store, settlement replicas, human-branch progression).
- The certification ledger/gate design correctly refuses to claim: `exit_ready=false`, `candidate_sha=null`, strict gate exit 1 — evidence-based non-claim, not gate breakage.
- Real-PG workflow recovered cleanly: unmigrated container → alembic 0→077 in one command; an asyncpg DSN-scheme error (`postgresql+asyncpg` rejected) failed loudly, corrected to plain `postgresql://`, no silent skip.

## What didn't
- AC4 remains UNVERIFIED and is not manufacturable from this lane: no hosted CI at the pinned candidate SHA (lane may not push; owner's PR #2751 is draft/conflicted at a different head with a Coverage-gate failure) and no deployed Entra/Google UAT (no reachable provider test bed). Captured comments contain zero owner artifacts — 15 new comments since the last round are all lane retros.
- Job directory again had no driver `check-*.log` files; driver verification unavailable (14th consecutive round).

## What might work next
- Owner supplies candidate-pinned hosted CI (green, at a SHA reachable from develop's future history) and deployed positive/negative email→Entra AND Google→scoped UI→policy-required signing UAT; then rebase/re-push PR #2751 to resolve its `dirty` state.
- At closure: set `exit_ready=true` with the exact `candidate_sha` and let `scripts/check-external-interaction-certification.py --gate` verify the claim against the tree; prefer a merge-commit PR so the tested SHA stays an ancestor (no ledger re-pin needed).
- If a future lane finds AC4 artifacts, only the ledger claims block certification — local evidence at this head is complete and freshly proven.
