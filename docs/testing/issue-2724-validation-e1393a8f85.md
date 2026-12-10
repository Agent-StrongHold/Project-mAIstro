# #2724 — verifier/writer round at `e1393a8f85`: independent re-verification, hold unchanged

**Verdict: NEEDS-DEEP-REVIEW (unchanged). This is not production certification
or integration approval, and no claim is made.**

Tested candidate: `e1393a8f85ddde0928e9aad67e7d312121746f2e` (lane head).
Job: `4e180105f657480a8e297ea743264cc3`. The recording commit changes only the
two documentation files this report lives in; it is not the tested SHA.
Incoming directive: do not trust the prior round's claims — re-check every
acceptance criterion against reachable production behavior. This round
re-derived all three wiring gaps from the code and re-executed the full
battery at the exact head. Every prior-round claim reproduced.

## The driver supplied no `check-*.log` files

The job directory held only dispatch/manifest/state/event files (no `*.log`),
so every result below was executed by this writer, fresh, at `e1393a8f85`.

## The three wiring gaps re-derived from code (not inherited)

1. **No production consumer of `authenticate_external_principal`.**
   `grep -rn "authenticate_external_principal" --include=*.py packages/ tests/`
   finds only the definition
   (`packages/hive-conductor/backend/services/oauth_login.py:632`) and test
   files. The maistro-server external door requires only the self-asserted
   `X-External-Identity` header —
   `packages/maistro-server/src/maistro_server/api/interactions.py:352`
   (`external_view`: "No workspace membership or session required") and its
   settle counterpart — and the A4 redeem door resolves recipient bindings
   only from an already-authenticated **member's** identity links
   (`packages/hive-conductor/backend/routes/interaction_access.py:110`,
   `verified_identity_links(principal.actor_id())`). A verified non-member
   principal cannot enter any shipped door.
2. **No durable `InteractionInviteStore`.**
   `packages/maistro-core/src/maistro/interactions/store.py` holds the
   protocol (`:34`) and the in-memory reference (`:106`) only; startup wires
   the process-local store
   (`packages/maistro-server/src/maistro_server/main.py:798`,
   `InMemoryInteractionInviteStore()`).
3. **Settlement never resumes the waiting NodeRun.**
   `grep -c "submit_hitl_answer|DurableRunStore|NodeRun|node_run"
   packages/maistro-core/src/maistro/interactions/gateway.py` → **0**;
   `settle` (`gateway.py:169`) records a settlement and returns, so the
   shipped door cannot drive graph continuation.

The slice-ownership boundary is documented in the shipped wiring itself
(`main.py:780-798`: durable invite and settlement state across restart and
replicas belongs to the canonical settlement slice #2721 / epic slice 5, the
multi-replica proof to #2724 / slice 7), so implementing the glue here would
cross the boundary the code documents. That is an owner decision, which is
why the verdict is NEEDS-DEEP-REVIEW rather than BLOCKED — unchanged from the
prior round.

## Executed commands (all `uv run` from the worktree root)

PG commands set `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721`
(container `maistro-test-2721-pg`, PG 18, confirmed running; the database was
confirmed fully migrated before use: 90 public tables, `alembic_version`
= `076`). The DSNless fail-loud behavior was verified separately.

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, `quality.yml:2567`) | **ADMISSIBLE, landed=9/9, missing=none**, exit 0 at `e1393a8f85`; every criterion EXECUTABLE |
| `ruff check .` / `ruff format --check .` | clean; 7984 files already formatted |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py -q` | **182 passed, 4 xfailed** |
| `pytest tests/{test_external_interaction_certification,test_external_interaction_production_vectors_2724,test_ci_quality_split,test_coverage_execution_topology}.py -q` | **321 passed, 4 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q` | **4 failed, 29 passed** — the same four strict requirement nodes: suspending-store race, invite reconstruction, forwarded-contact impersonation `[reveal]` and `[settlement]` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q` (real PG) | **13 passed, 1 xfailed, 0 skipped** |
| `pytest …test_pg_external_human_branch_requirements_2724.py --runxfail -q` (real PG) | **1 failed, 1 passed** — `multi-hop-requirement` reproduces strict; `single-hop-control` passes |
| `pytest …test_pg_external_settlement_replicas.py -q` with `MAISTRO_REQUIRE_PG_LEGS=1` and no DSN | **12 errors, fail-loud**: `RuntimeError: MAISTRO_REQUIRE_PG_LEGS is set but MAISTRO_TEST_PG_DSN is empty: the #2724 multi-replica settlement leg cannot run and must not be silently skipped` (`test_pg_external_settlement_replicas.py:264`) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **1074 passed, 76 skipped, 4 xfailed** (AC3 internal HITL regression) |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `python scripts/check-suite-inventory.py` / `check-doc-links.py` / `check-backlog-consistency.py` / `check-merge-markers.py` / `check-test-duplicates.py` / `check-contract-markers.py` | all exit 0 (all suites match inventory; 0 broken links; backlog OK) |
| `git fetch origin`; `git rev-list --left-right --count origin/develop...HEAD` | `0 131` — `origin/develop` still exactly `47fe63e702418cf271e00f80511f27ace619173c`; lane **131 ahead / 0 behind** — no develop sync conflict |

## AC-by-AC disposition at `e1393a8f85`

| Criterion | Evidence | Status |
| --- | --- | --- |
| AC1 no account; independent branches; restart/replay/race; revoked/forwarded fail safe | no-account/replay/revoked/expired/race vectors pass in the pack; impersonation + reconstruction + suspending-store requirement nodes fail strict under `--runxfail`; real-PG replicas 13 passed, multi-hop independence fails strict | **BLOCKED** on the three wiring gaps; deployed restart/cross-replica lifecycle UNVERIFIED |
| AC2 cross-tenant, weak factor, payload, wrong identity, scanner, malicious, cancellation | cross_tenant/payload_change/wrong_identity/scanner_get/malicious_input/CSRF/refusal-state vectors pass; weak_factor needs a verified principal at the door; end-to-end cancellation needs settle→NodeRun resumption | **BLOCKED** on the same wiring gaps |
| AC3 internal HITL regression | core/server 1074 passed / 76 skipped / 4 xfailed; Hive 169 passed — re-executed at the exact head | **EXECUTABLE**, locally green |
| AC4 exact SHA and CI/UAT evidence | exact SHA `e1393a8f85ddde0928e9aad67e7d312121746f2e` and full battery published here and in `issue-2724-current-attempt.md`; hosted CI/UAT unreachable from this lane (no GitHub mutation permitted, no deployed provider bed) | **UNVERIFIED** beyond local |
| DOD merged production path | gate still refuses claims: `admissible=True, certified=False`; the three code-verified wiring gaps stand | **NOT MET** |

## Re-entry condition (unchanged from `issue-2724-validation-97c98f37dd.md`)

1. An owner decision lands the glue: consume `authenticate_external_principal`
   at the external door, back `InteractionInviteStore` with a durable store,
   and reach `DurableRunStore.submit_hitl_answer` from settlement — each
   through the canonical seams named above.
2. The four strict requirement nodes turn green under `--runxfail`.
3. `certified=True` flips with a fresh battery at the flip commit and hosted
   CI/UAT evidence is attached by the merge.

No production, test or ledger-grant file changed in this round; no inventory
delta is claimed (no tests added — `check-suite-inventory.py` green).
