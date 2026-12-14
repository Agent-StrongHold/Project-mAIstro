# #2724 — verifier/writer round at `52476e246f`

**BLOCKED. This is not production certification or integration approval.**

Tested candidate: `52476e246f20c8986ce3007dea28fefdeac26c76` (exact lane head;
a docs-only increment over `cc5fc13628` — `git diff cc5fc13628..HEAD` touches
only `docs/testing/`, zero non-docs files). The incoming block was re-diagnosed
live, **not** as a develop sync conflict: `git fetch origin` executed this round,
`origin/develop` is still exactly `47fe63e702418cf271e00f80511f27ace619173c`
(merge-base equals the base), lane **122 ahead / 0 behind** — there is nothing
to merge. The frozen dispatch snapshot (2026-12-10T03:37Z) shows issue #2724
open, all nine prerequisite issues (#2705, #2706, #2707, #2712, #2713, #2719,
#2720, #2721, #2722) still **open**, `linked_pr_heads` empty, and no A2 (#2706)
or A8 (#2721) implementation among the 26 open PRs.

## Scope and prior-attempt diagnosis

No driver `check-*.log` files were shipped in this job's directory, so the
battery below was executed fresh by this writer (logs in the job `validation/`
directory). Blocker sites were re-read first-hand at this exact SHA:

- `packages/maistro-server/src/maistro_server/api/interactions.py` —
  `external_view`/`external_settle` bind the principal straight from the
  `X-External-Identity` header (`x_external_identity: Annotated[str, Header()]`
  at `:353`/`:391`, `identity = x_external_identity` at `:361`/`:404`); the
  header string is the only identity proof at this door.
- `packages/maistro-server/src/maistro_server/main.py:798` — startup composes
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`;
  `InMemoryInteractionInviteStore`
  (`packages/maistro-core/src/maistro/interactions/store.py:106`) is still the
  only `InteractionInviteStore` implementation in `maistro-core`.
- `authenticate_external_principal` has **zero consumers under
  `packages/*/src`**. Refined this round: the seam does exist in the sibling
  reference app (`packages/hive-conductor/backend/services/oauth_login.py:632`,
  exercised by `test_google_external_principal.py` /
  `test_entra_product_wiring.py`), but nothing in the `maistro-server`
  composition calls it — wiring it into the external door is exactly A2's
  (#2706) unlanded implementation, so doing it in this certification lane would
  duplicate another lane's assigned issue (the DoD's "no parallel authority"
  boundary, recorded since the first round).

## Executed battery (all from the worktree root, `uv run`)

| Command | Actual result | Job log |
| --- | --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; `admissible=true certified=false missing=[]` at this exact SHA; landed=9/9 | `check-certification-gate-json.log` |
| `python scripts/check-external-interaction-certification.py --gate` | exit 1; refuses certification | `check-certification-gate.log` |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | exit 0; 314 passed, 4 xfailed | `check-certification-pack.log` |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | exit 1; **4 failed, 22 passed** — impersonation `[reveal]`/`[settlement]`, invite reconstruction, suspending-store race | `check-production-vectors.log` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q -rs` with `MAISTRO_REQUIRE_PG_LEGS=1` and `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721` | exit 0; **13 passed, 1 xfailed, zero skipped** on the still-running `maistro-test-2721-pg` container | `check-pg-replicas.log` |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q --tb=line` (same PG env) | exit 1; **1 failed, 1 passed** — the multi-hop independent-progress requirement; single-hop control passes | `check-pg-branch-requirement.log` |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | exit 0; 1074 passed, 76 skipped, 4 xfailed | `check-hitl-regression.log` |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | exit 0; 169 passed, 5250 deselected | `check-hive-hitl.log` |
| `ruff check .` ; `ruff format --check .` | both exit 0 | `check-documentation-gates.log` |
| `python scripts/check-{suite-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py` (each separately) | all six exit 0 | `check-documentation-gates.log` |
| `git diff --check` ; `git diff --numstat <base> HEAD -- quality/` | exit 0; quality-ledger rows changed vs develop: **0** | `check-documentation-gates.log` |

PG-DSN reproduction note (unchanged from the previous round): the PG legs hand
`MAISTRO_TEST_PG_DSN` straight to asyncpg — a `postgresql+asyncpg://` scheme
fails loud, use a plain `postgresql://` URL.

## Actual failures and evidence boundaries (unchanged)

- Forwarded-link impersonation: GET **200** / POST **201** with a valid
  forwarded token plus a copied recipient contact, without provider
  verification — the door trusts the self-asserted header pending #2706.
- Invite reconstruction: an old invite 404s while a newly issued invite 200s
  after store reconstruction pending #2721 (store-level probe, not a deployed
  process restart).
- Suspending-store race requirement: a store that suspends inside the
  check/write window settles a one-use invite once per concurrent request;
  the shipped non-suspending store's single-winner behavior is separately
  executed coverage (`TestAC1RaceBoundary`) and on real PG
  (`test_pg_external_settlement_replicas.py`).
- Real-PG multi-hop: `independent-2`/`independent-3` complete only after the
  human answers; single-hop control passes — documented deferred-successor
  semantics awaiting #2721, not an infrastructure failure.

The HTTP fixture uses the shipped ASGI app but does not execute deployment
startup, email transport, federated login, UI, signing or canonical
HTTP-to-NodeRun continuation. Strict xfails remain unmet requirements, never
certification coverage. Hosted CI, provider environments and UAT remain
**UNVERIFIED** and cannot be produced from this lane (no GitHub mutations
permitted; no deployed Entra/Google test bed reachable).

## AC-by-AC disposition

| Criterion | Executed evidence and remaining gap |
| --- | --- |
| AC1 accountless; independent branches; restart/replay/race; revoked/forwarded safety | Local accountless/replay/revocation/race controls pass (pack 314 passed / 4 xfailed); impersonation, reconstruction and suspending-store requirements fail under `--runxfail`. Real-PG settlement controls pass; multi-hop independence fails. Deployed restart and cross-replica HTTP lifecycle **UNVERIFIED**. |
| AC2 tenant; weak factor; payload; identity; scanner; malicious input; cancellation | Local tenant/payload/contact/scanner/malicious-input refusals pass; real-PG cancellation seam executes. Header comparison is not verified identity; weak-factor/provider assurance and deployed signed-response cancellation **UNVERIFIED**. |
| AC3 internal HITL | 1074 passed / 76 skipped / 4 xfailed (core+server selected); Hive 169 passed. Skips/xfails are not passes; hosted-CI preservation **UNVERIFIED**. |
| AC4 exact SHA and CI/UAT | Exact SHA `52476e246f…` and the itemized battery are published here and in the current-attempt index. Hosted CI artifacts, provider environment and UAT **UNVERIFIED**. |
| DoD merged production path; no parallel authority | **NOT MET**: strict gate exits 1; four HTTP/seam probes and one PG requirement fail at this SHA. No production behavior, ledger, grant, scheduler, event or authorization authority changed (`quality/` 0 rows vs develop). |

Repository instructions and ADRs were re-read; canonical
`Goal -> Graph -> Run -> NodeRun -> Attempt` is untouched. No tests were added
or changed this round, so no inventory delta is claimed.

**Re-entry condition (unchanged):** material verified-principal integration
(#2706/#2719) and durable invitation/canonical settlement with multi-hop
progress (#2721) landing on `origin/develop`, then actual provider-backed
deployment, hosted CI and UAT evidence. Retrying an unchanged candidate cannot
lift the hold; the fifth consecutive reproduction confirms the battery is
stable and the hold is purely upstream.

Progress: checked 1 issue; certified 0; skipped 0. Known requirement failures:
four HTTP/seam probes and one PG multi-hop case, reproduced at this SHA.
