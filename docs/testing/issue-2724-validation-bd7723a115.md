# Independent deep review at `bd7723a115` — full battery reproduces, NEEDS-REPAIR stands

Repair job `de88a210b4074d65944240dca013a2f7` (lane L2724, phase repair). This round
resolves the prior block's "worker requested attention: NEEDS-DEEP-REVIEW" by executing
the focused deep review itself: the verify round's findings were not trusted, every
acceptance criterion was re-derived from the issue body and re-executed against reachable
production behavior at the exact head `bd7723a115830943718014a2640d9b0b1ac646a0`
(develop base `47fe63e7`; `origin/develop` still tips at `47fe63e702`, so nothing
upstream moved and no sync conflict exists).

## Executed battery (scratch PostgreSQL `maistro_verify_2724_repair` on a dedicated pg18 container at `127.0.0.1:5435`, `MAISTRO_TEST_DATABASE_URL` + `MAISTRO_TEST_PG_DSN` + `MAISTRO_REQUIRE_PG_LEGS=1`; alembic `upgrade head` applied to `077`, confirmed by SQL)

| Command (after `uv run`) | Result |
| --- | --- |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7995 files already formatted) |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q` | **31 passed / 3 xfailed** |
| same + `--runxfail` | **3 failed / 31 passed** — exactly `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite` (in-memory reference store by construction) and `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` / `[settlement]` |
| driver CI argv pack with PG legs required: `test_gateway_2719.py test_pg_invite_store.py test_pg_external_human_branch_requirements_2724.py test_pg_external_settlement_replicas.py test_interaction_invite_store_composition.py` | **80 passed / 1 xfailed** (the multi-hop A8 continuation xfail) |
| `test_pg_external_human_branch_requirements_2724.py` + `--runxfail` | **1 failed / 1 passed** — `multi-hop-requirement` raises `_IndependentBranchBlocked: ['independent-2', 'independent-3'] completed only after the human answered` (`test_pg_external_settlement_replicas.py:653`); `single-hop-control` passes |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py tests/test_unit_suite_execution_partition.py -q` | **145 passed** |
| `pytest tests/test_external_interaction_certification.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **184 passed** |
| migration pins on real PG (`test_goal_installed_base_upgrade`, `test_legacy_principal_ownership_live`, `test_capability_invocation_effect_index_migration`; note: the live leg needs a plain `postgresql://` URL in `MAISTRO_TEST_DATABASE_URL`) | **13 passed** |
| `python scripts/check-external-interaction-certification.py --json --gate` | exit 0 — **ADMISSIBLE, landed=9/9, certified=false** at sha `bd7723a11583…` |
| `python scripts/check-suite-inventory.py` for `tests`, `packages/maistro-core/tests`, `packages/maistro-server/tests` | ok × 3 — recorded inventories match |
| `pytest packages/maistro-core/tests/runs/test_human_pause_reasons.py -q` | 21 passed (internal HITL pause semantics) |
| CI-exact vulture ratchet (`packages/*/src --min-confidence 60 --exclude '*/third_party/*'` via `check-vulture-baseline.py`) | **1196 = 1196**, exit 0 — no ledger amendment |

## Re-derived from code at this head, not inherited

- **AC1 forwarded-link safety — OPEN, slice-owned (A2 #2706 / A6 #2719).**
  `packages/maistro-server/src/maistro_server/api/interactions.py` `external_view`
  (~`:351-376`) and `external_settle` (~`:391-413`) bind the principal from the
  self-asserted `X-External-Identity` header (`identity = x_external_identity`);
  `authenticate_external_principal`
  (`packages/hive-conductor/backend/services/oauth_login.py:632`) has **zero** callers
  under `packages/` outside its definition (grep verified). The `--runxfail`
  reproduction above is the executed negative.
- **AC1 independent branch progress — OPEN, slice-owned (A8 #2721).**
  `packages/maistro-core/src/maistro/interactions/gateway.py` `settle`
  (`:203-233`) does `record_use` → `mark_settled` → `record_settlement` on the invite
  store only; `settle_interaction`
  (`packages/maistro-core/src/maistro/graph/durable_runs/interaction.py:899`) and
  `DurableRunStore.submit_hitl_answer` have no production callers (grep verified), so
  the waiting NodeRun is never resumed. The real-PG `--runxfail` reproduction above is
  the executed negative; routing settlement through `submit_hitl_answer` would itself
  be the canonical seam, not a parallel authority.
- **Durable invite store — CLOSED at `2b58edd67e`, re-confirmed.**
  `packages/maistro-server/src/maistro_server/main.py` composes
  `PgInteractionInviteStore` whenever the spine has a pool; the real-PG
  `test_pg_invite_store.py` legs (fresh-pool restart reconstruction, settlement audit,
  two-replica one-use race, revocation beats late settle) passed inside the 80-test pack.

## Hosted CI / UAT (AC4) — still UNVERIFIED from this lane

Live read-only check-run query at the head (this round): every check completed except
`test` (in_progress) and the `gates-ran` commit status (pending) — including
`postgres (pg17)` and `postgres (pg18)` **success**, `hive-conductor-e2e` and
`-ui` **success**, `Quality gate`, `CodeQL`, `SAST`, `lint-and-type-check` success.
No complete green battery exists yet, and UAT / provider (Entra/Google) evidence
remains absent. The tested head `bd7723a115` is now named in-tree here and in
[issue-2724-current-attempt.md](issue-2724-current-attempt.md) (the self-referential
limitation — a commit cannot contain its own SHA — is inherent to the per-round chain;
each round names the head it tested, and the merge/PR head is published by GitHub).

## Closure-keyword precondition — unchanged, re-verified

`git log` over `47fe63e702..HEAD` confirms the matcher-matching substring `close #2724`
in the bodies of `74cd849000`, `0ac8059f448f`, `f7a85c6ee841`, `d33ea55dd667`; the
ruleset allows rebase, so non-squash integration would auto-close #2724. Rewording is a
history rewrite that moves descendant ledger-cited SHAs and stays an integration
precondition, not a lane action. PR #2751 remains DRAFT with a refs-only body.

## Verdict

**NEEDS-REPAIR stands** (issue-level certification, not branch health): AC1
`independent_branch_progress` and forwarded-link safety are unmet and slice-owned
(#2706, #2719, #2721 — all open at capture); AC4's hosted `test` workflow / `gates-ran`
completion and UAT evidence are absent; the DoD "merged production path" is unmet
(PR #2751 DRAFT). Everything lane-owned is green at this head: gates repaired and
reproduced, ledgers truthful, inventories matched, canonical
`Goal -> Graph -> Run -> NodeRun -> Attempt` untouched.
