## What I tried
- Froze scope to #2724 at 22533ade50fde52f8b137c5ea0215eac1169991f; initial tree clean. Retained all prior implementation; no remote operations.
- Read supplied dispatch context, prior retrospective, current evidence, accepted ADR-083026-6c72, canonical_settlement.py and adjacent composition/PG tests.
- Ran exact requested vulture gate, ruff check/format, strict certification, focused pytest (core settlement, server gateway/composition, root certification/vectors), hive HITL regression and suite inventory, all via uv run with 1200-second timeouts.
- Updated docs/testing/issue-2724-current-attempt.md with current-head results, not earlier claims. Worker logs are in job 7b340b394c7943259eb02791e0a76ab4.
- Tried existing real-PG container with observed configuration and an in-container SQL identity probe; stopped bounded setup investigation after two failures rather than infer a migrated DB.
- Smallest independent deliverable is truthful current-head verification; earlier no-artifact cycles cannot be solved by repeating local-only tests or manufacturing owner evidence.
- Salvaged and completed in-progress merge of origin/develop `fb5ff64db236f5a803117fa0d460bd2c0240913c` (#2839/#2827 fusion graph) by resolving the sole conflict in `ATTEMPT-RETRO.md` (preserving L2724 retrospective; #2827 retro preserved in `fb5ff64db2`).

## What worked
- Exact vulture: 1196 reviewed identities -> 1196 findings, unclassified 0 (worker-vulture.log). No ledger repair justified.
- Ruff check and format clean (8096 files); git diff --check clean.
- Focused pytest: 318 passed, 1 xfailed (worker-acceptance.log); internal HITL: 169 passed (worker-hitl.log). Xfail is not production evidence.
- Suite inventory: 21 suites / 41628 unique identities / zero duplicates (worker-inventory.log). No tests added, no inventory delta.
- Strict gate reports ADMISSIBLE 9/9 at exact supplied SHA while refusing certification; ledger honestly remains exit_ready=false, candidate_sha=null, claims={}.
- Canonical adapter delegates to settle_interaction; no new authority or production changes.

## What didn't
- No driver `check-*.log` files exist in the supplied job directory; no driver verification claimed.
- Strict certification command exited 1: source/composition admissibility is not lifecycle certification.
- First PG setup failed with "KeyError: 'POSTGRES_USER'" (optional variable absent).
- Retry connected to observed postgres identity/default DB but failed with 'asyncpg.exceptions.UndefinedTableError: relation "alembic_version" does not exist'. No PG tests ran this round; previous PG green claims remain historical only.
- Deployed email -> Entra AND Google -> scoped UI -> policy-required exact-effect signing -> canonical continuation and green hosted CI at this candidate remain UNVERIFIED. This lane cannot push or manufacture deployed UAT.

## What might work next
- Owner supplies the actual migrated test-database identity; run fail-loud PG battery with MAISTRO_REQUIRE_PG_LEGS=1 after verifying revision 077.
- Owner supplies green hosted CI pinned to candidate SHA and deployed provider positive/negative UAT; only then record truthful claims and rerun strict certification.
- Do not amend matching debt ledgers, weaken gates or repeat local-only rounds expecting release certification. Current outcome is BLOCKED, not integration approval.
