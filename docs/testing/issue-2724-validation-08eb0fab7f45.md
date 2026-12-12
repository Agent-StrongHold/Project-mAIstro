# Issue #2724 validation at head `08eb0fab7f4550f383e4f2ea3c13b2a9f4b5c65d` — job `45275d95b9694921a3968f7861a7c00c`

Independent verifier/writer round, 2026-12-12. Tested SHA is the lane head
`08eb0fab7f4550f383e4f2ea3c13b2a9f4b5c65d` (merge of origin/develop
`5eb655390f683e20db32aaa5320c045cd09f8378` into the lane branch, carrying the
C901 `lifespan` refactor `719f5f8452`). Merge-base with the base
`5eb655390f` is the base itself: **zero develop drift**. Worktree was clean on
arrival; this round changes documentation only (this note, the current-attempt
history entry, `ATTEMPT-RETRO.md`). No GitHub mutation, no ledger edits (none
justified: vulture reproduces 1196 = 1196 with nothing eliminated).

The driver job has **no `check-*.log`** (verifier `checks: []`), so all
verification below was executed in-lane, fresh, at this head. Every Python
command used `uv run` with long timeouts.

## Static gates (CI-exact arguments)

| Command | Outcome |
| --- | --- |
| `uv sync --locked --extra dev` (later `--all-extras` for the mypy gate) | exit 0 |
| `ruff check .` | **exit 0** — the historical `C901 lifespan is too complex (12 > 10)` (job `a4641f06`'s `check-1.log`, head `fc8b692a5743`) does **not** reproduce at this head; refactor `719f5f8452` holds after the develop merge |
| `ruff format --check .` | exit 0; 8054 files already formatted |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` | exit 0; **1196 reviewed identities = 1196 findings**, unclassified 0, base `5eb655390f68` vs candidate `08eb0fab7f45` |
| `python scripts/check-radon-baseline.py` | exit 0; **124 = 124** C-or-worse blocks |
| `python scripts/check-route-permissions.py` | exit 0; 43 declared, 0 tolerated undeclared prefixes, none new |
| `python scripts/check-reachability.py` | exit 0; 1620 production modules, 75 unreachable (ratchet green) |
| `python scripts/check-promotion-surface.py` | exit 0; promotion surface ok |
| `python scripts/check_direct_effects.py` | exit 0; 49 direct-effect call sites, all dispositioned |
| `python scripts/check_enumerations.py` | exit 0; no new enumeration gaps |
| `python scripts/check-suite-inventory.py` | exit 0; **21 suites match** the recorded inventory, no duplicate evidence |
| `mypy --strict packages/maistro-core/src` (after `uv sync --locked --all-extras`, CI-exact) | **Success: no issues found in 919 source files**. (First run with `--extra dev` alone reported 1 `maistro_bootstrap.cli` import-not-found — an environment artifact, not a code error.) |

## Certification gate

| Command | Outcome |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` | report: **ADMISSIBLE, landed 9/9, 0 partial, 0 absent** at `08eb0fab7f4550f383e4f2ea3c13b2a9f4b5c65d`; 1592 non-test source files and 672 route strings inspected |
| Same script `--require-admissible` | **exit 0** |
| Same script `--gate` | **exit 1 (fail-closed)** — verdict ADMISSIBLE, not CERTIFIED; ledger `exit_ready: false`, `candidate_sha: null`, `claims: {}`. Nothing is claimed; #2724 stays open. First invocation captured exit codes through a `tail` pipe (`$?` read tail's status); re-ran with direct redirection to record true codes. |

## Executed test battery (all fresh at this head)

Postgres legs ran against the retained PG18 container
`maistro-2724-fe241628-pg` (restarted, data preserved; port mapping moved to
`127.0.0.1:55560`), DSN
`postgresql://postgres:…@127.0.0.1:55560/cert2724`, `alembic current` →
**`077 (head)`**, `alembic upgrade head` → exit 0 no-op, with
`MAISTRO_REQUIRE_PG_LEGS=1` so a missing leg errors instead of skipping.

| Command | Outcome |
| --- | --- |
| `pytest tests/test_external_interaction_certification.py -q` | **154 passed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q -rx` | **34 passed, 1 xfailed** — the xfail is strict and documented: `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite` ("the in-memory reference store loses outstanding tokens on reconstruction; startup composes the durable store"); production behavior is covered by the real-PG durable store and SIGKILL-restart legs below |
| `pytest packages/maistro-server/tests/api/test_pg_external_continuation_2724.py packages/maistro-server/tests/api/test_process_restart_2724.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q` (real PG, fail-loud) | **23 passed, 0 skipped** — HTTP/PG continuation, real-process SIGKILL restart, verified-principal OIDC door, cross-replica settlement/replay/race |
| `pytest packages/maistro-core/tests/interactions -q` (real PG, fail-loud) | **116 passed, 0 skipped** (without DSN: 99 passed, 17 skipped — the skip delta is the PG parametrizations) |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py packages/maistro-server/tests/api/test_interaction_invite_store_composition.py packages/maistro-server/tests/api/test_external_oidc_door_2724.py -q` (real PG, fail-loud) | **47 passed, 0 skipped** |
| `pytest packages/hive-conductor/backend/tests/test_hitl_authorization_service.py test_hitl_door.py test_hitl_durable_approval.py test_hitl_external_surface.py test_hitl_timeout_cancel.py -q` | **79 passed** (AC3 internal HITL regression) |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/test_external_interaction_surface.py packages/hive-conductor/backend/tests/test_approvals_ui_contract.py test_external_principal_conversion.py test_google_external_principal.py -q` | **179 passed** |
| `pytest packages/maistro-core/tests/graph/durable_runs/test_mixed_frontier_independence.py test_parked_pause_guards_2724.py packages/maistro-core/tests/interactions/test_external_canonical_settlement_2724.py test_pg_invite_store.py test_principal_seam_2724.py test_gateway_2719.py -q` (real PG, fail-loud) | **99 passed, 0 skipped** |

## Acceptance disposition at this SHA

| Criterion | Evidence |
| --- | --- |
| AC1: no account required, independent branches progress, restart/replay/race, revoked/forwarded links fail safely | **Executed green locally**: `test_no_account_required_views_and_settles_without_any_session`, `test_replay_of_a_spent_token_fails_closed`, `test_revoked_link_fails_closed`, `test_expired_link_fails_closed`, `test_forwarded_link_is_answered_as_unknown`, `test_forwarded_link_cannot_impersonate_recipient_by_header`, three one-use-token race tests (one pinned to a durable store requirement, one on a suspending store), `test_mixed_frontier_independence.py`, plus the real-PG SIGKILL restart suite. **Hosted/deployed reproduction remains owner-side** (see AC4). |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **Executed green locally**: `test_cross_tenant_tokens_and_ids_stay_in_their_own_workspace`, `test_weak_factor_below_the_composed_policy_is_refused_and_inert`, `test_payload_change_cannot_redirect_the_interaction`, `test_wrong_identity_never_distinguishes_itself_from_a_forgery`, both scanner-GET vectors, `test_malicious_input_is_refused_or_kept_inert`, `test_state_changing_request_without_the_csrf_header_is_refused`, plus `test_hitl_timeout_cancel.py` for cancellation. Same hosted caveat as AC1. |
| AC3: preserve internal HITL regression | 79 backend HITL + 179 durable-approval/external-surface/approvals-UI/principal-conversion tests passed; `TestAC3InternalHitlBoundary` confirms the internal HITL path stays out of reach of the external door. |
| AC4: publish exact SHA and CI/UAT evidence | Exact candidate SHA `08eb0fab7f4550f383e4f2ea3c13b2a9f4b5c65d` recorded here and in the preflight; the full CI-equivalent battery was executed in-lane and is listed above. **Hosted CI runs and deployed UAT remain UNVERIFIED / owner-side BLOCKED**: this lane cannot push, open PRs, or operate hosted infrastructure. The ledger stays honest (`exit_ready: false`) and the gate fails closed. |
| Definition of done | Production path exists in this branch's composition (9/9 surfaces landed, gateway + settlement routes reachable in the shipped OpenAPI); executable positive and negative tests exist and pass locally; canonical authority preserved (vectors: `test_canonical_authority_is_the_only_seam_the_door_reads`). Final merge to develop is an owner-side GitHub mutation this lane must not perform. |

## Limits of this evidence

Local execution only: real PostgreSQL and real process restart are covered, but
no live email provider, Entra/Google tenant, deployed UAT environment, or hosted
CI run was exercised. Skipped tests were converted to executed passes with
`MAISTRO_REQUIRE_PG_LEGS=1`; none were counted as evidence. The in-memory
reconstruction vector remains a documented strict xfail whose production
behavior is covered by the durable-store legs. Certification is not claimed:
`exit_ready` stays false until an owner supplies hosted CI/UAT evidence and
re-pins the ledger at the merge commit.
