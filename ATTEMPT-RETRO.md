## What I tried
- Frozen scope: #2724 only; supplied job d430d6cd93974bc0b59eef11021760b0 dispatch snapshot; starting head 427210d36d7932a83a81c7fd5735628a7fd75b7b. No remote mutations.
- Ran git log --oneline -20, git diff --stat, git status --short: inherited tree clean; preserved all implementation. Only ATTEMPT-RETRO.md changed this round.
- Prior rounds stopped on missing candidate CI/deployed UAT, not an evidenced local code defect. Chose focused independent validation, not speculative production changes.
- Read repository instructions, accepted ADR-082826-d9f5 (sole canonical RunStore authority), proposed ADR-120826-b7f4 (context, not accepted authority), canonical_settlement.py and adjacent gateway tests. No scheduler, store or authorization changes.
- Ran uv run ruff check .; uv run ruff format --check .; CI-exact vulture; certification --require-admissible and --gate; focused pytest and suite inventory (details below). Long timeouts used.
- Real-PG validation used retained issue-owned container maistro-2724-fe241628-pg on loopback :55560; independently queried alembic_version=077; MAISTRO_REQUIRE_PG_LEGS=1. No database reset or container deletion.

## What worked
- Ruff check and format --check: exit 0, 8072 files formatted. git diff --check: exit 0.
- uv run python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*': exit 0, 1196 reviewed identities -> 1196 findings, unclassified=0. No ledger amendment warranted even under the CI-repair permission.
- uv run python scripts/check-external-interaction-certification.py --require-admissible: exit 0, 9/9 surfaces ADMISSIBLE, certified=False. Explicitly composition/source preflight, not deployed certification.
- uv run pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q: 228 passed, 1 xfailed (36.69s).
- Required-PG pytest -x -q -rs: 163 passed, 0 skipped (50.23s). Paths: packages/maistro-core/tests/interactions; core tests/runs/test_pg_external_settlement_replicas.py and test_pg_external_human_branch_requirements_2724.py; core tests/graph/durable_runs/test_mixed_frontier_independence.py and test_parked_pause_guards_2724.py; server tests/api/test_external_oidc_door_2724.py, test_process_restart_2724.py, test_pg_external_continuation_2724.py and test_interaction_invite_store_composition.py.
- uv run python scripts/check-suite-inventory.py: exit 0, 21 suites match. No test additions/removals; no inventory delta required.
- AC1 local evidence: no-account, replay/race/revocation vectors plus real-PG independent branch progress and genuine subprocess restart legs pass. Deployed email/provider/UI lifecycle remains UNVERIFIED.
- AC2 local evidence: adversarial vectors, signed provider-test OIDC tokens, real-PG identity/assurance/cancellation refusal legs pass. Deployed provider/UI/exact-effect signing remains UNVERIFIED.
- AC3 local regression: gateway and canonical forwarding tests pass in the 228-test pack. These tests are not represented as live-provider evidence.

## What didn't
- AC4 and DOD remain UNVERIFIED: no candidate-SHA green hosted CI or deployed Entra/Google whole-path positive/negative UAT supplied. Exact locally tested SHA is recorded above, not claimed as a certified candidate.
- Strict uv run python scripts/check-external-interaction-certification.py --gate exits 1: "Verdict: **ADMISSIBLE** (admissible=True, certified=False)". Expected fail-closed refusal; evidence ledger remains exit_ready=false, candidate_sha=null, claims={}; untouched.
- Supplied job directory has no check-*.log. Driver verification claims cannot be independently inspected; local commands above were actually executed instead.
- Snapshot helper initially raised "AttributeError: 'list' object has no attribute 'get'". Corrected the list schema and reran only that failed summary: hosted fc8b692a57433c34296d4b37be81f0875d85a360 has 9 failures, 75 successes, 1 skip (including failed exact-debt-ledger); it is not the current tested head. Local vulture is clean, so no guessed ledger repair was made.
- New primary-issue comments since the prior capture are only lane start/block/retro records, not new owner certification artifacts. No GitHub re-fetch performed.
- One documented in-memory reconstruction xfail remains in vectors; it is NOT restart proof. Fresh real-PG subprocess restart test above supplies local restart evidence instead.

## What might work next
- Release owner must supply green hosted CI at an exact candidate SHA and deployed whole-path Entra AND Google positive/negative UAT: delivered email -> verified identity -> scoped UI -> policy-required exact-effect signing -> canonical continuation.
- Only after genuine artifacts exist, record claims through the authorized certification workflow and require --gate exit 0 with a fresh required-PG battery at that candidate. Do not weaken gates or relabel loopback provider tests as deployed UAT.
- Avoid dispatching another local-only repair without new failed local evidence or owner artifacts: this round independently reproduced the external evidence blocker.
- Checked=1; done=0 certified; skipped=0; errors=1 recovered snapshot-helper schema error; next=owner certification artifacts. BLOCKED, not integration approval.
