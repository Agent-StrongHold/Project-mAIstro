# #2724 — verifier/writer round at `cc5fc13628`

**BLOCKED. This is not production certification or integration approval.**

Tested candidate: `cc5fc1362823ccfe105b85d263d0c20a064536be` (exact lane head).
Base `47fe63e702418cf271e00f80511f27ace619173c` is the merge-base; origin/develop
is unmoved at the base (0 behind), so the incoming block was **not** a develop
sync conflict. The immediately prior job (`eb912fed209b457f88c3b8a2a149bdf8`)
died on a provider 429 at ~1s having performed **zero work** — there was no
incoming artifact to salvage beyond the existing clean tree, which was preserved
untouched. The recording commit changes only this report and the current-attempt
index; it is not the tested SHA.

## Scope and prior-attempt diagnosis

No driver `check-*.log` files were shipped in this job's directory, so the
battery below was executed fresh by this writer. The frozen dispatch snapshot
(2026-12-10T03:08Z) shows all nine prerequisite issues (#2705, #2706, #2707,
#2712, #2713, #2719, #2720, #2721, #2722) still **open**, and no A2 (#2706) or
A8 (#2721) PR among the 26 open PRs. Recent issue comments are bot progress
markers only.

Blocker sites re-read first-hand at this exact SHA, unchanged from prior rounds:

- `packages/maistro-server/src/maistro_server/api/interactions.py` —
  `external_view`/`external_settle` take the principal directly from the
  `X-External-Identity` header (`identity = x_external_identity`) and trust the
  gateway's string match; no provider-verified identity seam exists
  (`authenticate_external_principal` has zero references under `packages/*/src`).
- `packages/maistro-server/src/maistro_server/main.py:798` — startup composes
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`;
  `InMemoryInteractionInviteStore` (`packages/maistro-core/src/maistro/interactions/store.py:106`)
  remains the only `InteractionInviteStore` implementation.

## Executed battery (all from the worktree root, `uv run`)

| Command | Actual result | Job log |
| --- | --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; exact candidate SHA; ADMISSIBLE, certified=false, landed=9/9, missing=none | `check-certification-gate.log` |
| `python scripts/check-external-interaction-certification.py --gate` | exit 1; refuses certification | `check-certification-gate.log` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | exit 0; 314 passed, 4 xfailed | `check-certification-pack.log` |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | exit 1; **4 failed, 22 passed** — exactly the A2/A6 impersonation pair (`[reveal]`, `[settlement]`), the A8 reconstruction probe and the suspending-store race probe | `check-production-vectors.log` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q -rs` with `MAISTRO_REQUIRE_PG_LEGS=1` and `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721` | exit 0; **13 passed, 1 xfailed, zero skipped** on `maistro-test-2721-pg` (alembic head `076` = tree `076_referral_attribution.py`) | `check-pg-replicas.log` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q --tb=line` (same PG env) | exit 1; **1 failed, 1 passed** — the multi-hop independent-progress requirement | `check-pg-branch-requirement.log` |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -x -q` | exit 0; 1074 passed, 76 skipped, 4 xfailed | `check-hitl-regression.log` |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -x -q` | exit 0; 169 passed, 5250 deselected | `check-hive-hitl.log` |
| `ruff check .` ; `ruff format --check .` | both exit 0; 7974 files already formatted | `check-ruff.log` |
| `python scripts/check-{suite-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py` (each separately) | all six exit 0 | `check-documentation-gates.log` |
| `git diff --check` ; `git diff --numstat <base> HEAD -- quality/` | exit 0; quality-ledger rows changed vs develop: **0** | `check-documentation-gates.log` |

**DSN reproduction note (new, writer-diagnosed):** the PG legs hand
`MAISTRO_TEST_PG_DSN` straight to asyncpg, which rejects the SQLAlchemy
`postgresql+asyncpg://` scheme with
`ClientConfigurationError: invalid DSN: scheme is expected to be either
"postgresql" or "postgres"`. Use a plain `postgresql://` URL; a wrong-format DSN
with `MAISTRO_REQUIRE_PG_LEGS=1` fails loud (14 setup errors), so it cannot be
mistaken for a pass.

## Actual failures and evidence boundaries (unchanged)

- Forwarded-link impersonation: GET **200** / POST **201** with a valid
  forwarded token plus copied recipient contact, without provider verification —
  defeats the AC1 forwarded-link fail-safe on this server door pending #2706.
- Invite reconstruction: an old invite 404s while a newly issued invite 200s
  (store reconstruction, not an actual deployed process restart) pending #2721.
- Suspending-store race: 8 settlements for one one-use invite via a store
  double exposing the check/write window; not proof of a double spend on the
  shipped non-suspending store or across deployed PG-backed replicas.
- Real-PG multi-hop: `independent-2`/`independent-3` complete only after the
  human answers; single-hop control passes — matches the documented
  deferred-successor semantics, not an infrastructure failure.

The HTTP fixture uses the shipped ASGI app but does not execute deployment
startup, email transport, federated login, UI, signing or canonical
HTTP-to-NodeRun continuation. Strict xfails remain unmet requirements, never
certification coverage. Hosted CI, provider environments and UAT remain
**UNVERIFIED** and cannot be produced locally.

## AC-by-AC disposition

| Criterion | Executed evidence and remaining gap |
| --- | --- |
| AC1 accountless; independent branches; restart/replay/race; revoked/forwarded safety | Local accountless/replay/revocation controls pass; forwarded-link impersonation, reconstruction and race requirements fail. Real-PG settlement controls pass; multi-hop independence fails. Deployed restart and cross-replica HTTP lifecycle **UNVERIFIED**. |
| AC2 tenant; weak factor; payload; identity; scanner; malicious input; cancellation | Local tenant/payload/contact/scanner/malicious-input refusals pass; real-PG cancellation seam executes. Header comparison is not verified identity. Weak-factor/provider and deployed signed-response cancellation **UNVERIFIED**. |
| AC3 internal HITL | 1074 passed / 76 skipped / 4 xfailed (core+server selected); Hive 169 passed. Skips/xfails are not passes; hosted-CI preservation **UNVERIFIED**. |
| AC4 exact SHA and CI/UAT | Exact SHA and commands published above. Hosted CI artifacts, provider environment and UAT **UNVERIFIED**. |
| DoD merged production path; no parallel authority | **NOT MET**: strict gate exits 1; four HTTP/seam probes and one PG requirement fail. No production behavior, ledger, grant, scheduler, event or authorization authority changed. |

Repository instructions and ADRs (incl. ADR-059, ADR-120826-b7f4, ADR-081226-bb3a)
were re-read; canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` is untouched.
No tests were added or changed, so no inventory delta is claimed.

**Re-entry condition (unchanged):** material verified-principal integration
(#2706/#2719), durable invitation/canonical settlement and multi-hop progress
(#2721), then actual provider-backed deployment, hosted CI and UAT evidence.
Retrying an unchanged candidate cannot lift the hold.

Progress: checked 1 issue; certified 0; skipped 0. Known requirement failures:
four HTTP/seam probes and one PG multi-hop case, reproduced at this SHA.
