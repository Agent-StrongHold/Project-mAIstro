# #2724 — verifier/writer round at `0ac8059f448f`: full battery re-executed at the exact assigned head, NEEDS-REPAIR stands

**Verdict: NEEDS-REPAIR. Not production certification or integration approval;
no issue-closure claim is made.**

Tested head: `0ac8059f448f7d498671a7dd4f3579f0c9310861` (the exact assigned
head; the implementation under review remains `74cd849000db8224b752dcbbabaaf03d074c65f4`,
five commits below). Develop base `47fe63e702418cf271e00f80511f27ace619173c`.
Job: `2d3e46083b9940d086ae707ddf185689`. The diff from the previously reviewed
head `59ff19ff2c` is one docs-only commit (the prior round's review note), so
the code under test is unchanged; the battery below was still re-executed here
rather than inherited.

Context for this round: the prior verification job `84606ac9` recorded
NEEDS-REPAIR, but the driver rejected its evidence (`worktree_changed`) because
that round's recording commit advanced the head mid-run. This round therefore
executed every check at the frozen assigned head first and wrote only this note
afterwards (one docs-only commit, nothing else). Worktree entered clean.

## Driver-supplied deterministic checks

`check-0` uv sync clean; `check-1` ruff "All checks passed!"; `check-2` format
clean (7987 files); `check-3` pytest 49 passed / 14 skipped (the 14 skips are
the PG legs — see the fail-loud row below); `check-4` suite inventory matched
(`packages/maistro-core/tests`: 20844 collected node IDs, 0 duplicates).

## Independent re-execution at `0ac8059f448f` (all `uv run`)

| Command | Observed result |
| --- | --- |
| `pytest tests/test_external_interaction_certification.py -q` | **153 passed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q` | **31 passed, 3 xfailed** |
| same, `--runxfail` | **3 failed / 31 passed** — `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`, `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` and `[settlement]`; reproduced exactly as recorded |
| `pytest packages/maistro-core/tests/interactions/test_gateway_2719.py -q` | **49 passed** (incl. the guarded-consumption race cases) |
| real PG `maistro-test-2721-pg` (127.0.0.1:5434) via `MAISTRO_TEST_PG_DSN` (plain `postgresql://` asyncpg DSN — the `+asyncpg` SQLAlchemy form is rejected by asyncpg): `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q` | **1 failed / 13 passed** — `multi-hop-requirement` independent-branch progress fails strict; single-hop control and all replica/crash/forgery/deadline cases pass |
| `MAISTRO_REQUIRE_PG_LEGS=1` with no DSN, same two files | **14 errors** — the leg refuses to bank skips as evidence (fail-loud property holds) |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **963 passed, 76 skipped, 4 xfailed** (the 76 skips are the PG legs, executed in the row above) |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `python scripts/check-external-interaction-certification.py --json --gate` | **exit 1**; `admissible=true`, `certified=false`, landed=9/9, verdict ADMISSIBLE |
| same, `--require-admissible` / no flags | exit 0 / exit 0 (the CI step is fail-closed while `exit_ready` stays false) |
| `python scripts/check-suite-inventory.py --suite tests/` | PASS — 7544 collected node IDs, 0 duplicates |
| `python scripts/check-merge-markers.py` / `python scripts/check-doc-links.py` | PASS / PASS |
| `uv run ruff check .` / `uv run ruff format --check .` | pass / 7987 files clean |
| `git diff 47fe63e7..HEAD -- quality/ tests/fixtures/ci_quality_obligations.json` | `quality/*.json` **unchanged**; only the CI-obligations fixture gained the A10 gate hash (wiring, not a ledger edit) |

## Production wiring gaps re-confirmed at source (this head, not inherited)

1. **Self-asserted external identity.** `packages/maistro-server/src/maistro_server/api/interactions.py:353`
   and `:391` bind the plain `X-External-Identity` header and pass it straight
   into `gateway.resolve`/`settle`; there is no verified-principal check on
   this door.
2. **Verified-principal verifier has no production consumer.**
   `packages/hive-conductor/backend/services/oauth_login.py:632` defines
   `authenticate_external_principal` (identity-proof only, no account/membership
   side effects); a repo-wide search finds references only in
   `packages/hive-conductor/backend/tests/` — no shipped route consumes it, and
   `packages/hive-conductor/backend/routes/interaction_access.py:110` resolves
   invitation bindings solely from an already-authenticated member's identity
   links. Correction to the prior round's phrasing: the symbol lives in
   hive-conductor's backend layout, not under `packages/*/src`; the
   zero-consumer conclusion is unchanged across both layouts.
3. **In-memory invite store in shipped startup.** `packages/maistro-server/src/maistro_server/main.py:798`
   wires `InMemoryInteractionInviteStore()`; outstanding invites are
   process-local (the code's own comment assigns durability to #2721).
4. **Settlement does not resume the waiting NodeRun.** `packages/maistro-core/src/maistro/interactions/gateway.py:169`
   `settle` records `record_use`/`mark_settled`/`record_settlement` in the
   invite store and returns; no canonical `DurableRunStore` continuation call
   exists on this path (the durable seam itself is exercised directly on real
   PG by the settlement-replicas suite, not through the HTTP door).
5. **Premature closure keyword.** Commit `74cd849000`'s message body ends
   "this commit does not close #2724" — the substring `close #2724` matches
   GitHub's closure keyword pattern, which ignores negation; merging as-is
   would auto-close #2724. The PR body is clean (`Refs #2724`). Reword before
   integration.

## Acceptance disposition at this head

| Criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1 no account, independent branches, restart/replay/race, revoked/forwarded fail safely | no-account, replay, revoked, expired, race (single winner, no oracle), PG replica/crash/forgery/deadline cases pass locally. **Forwarded-link impersonation fails strict; store-restart reconstruction fails strict; PG independent multi-hop branch progress fails strict.** Deployed lifecycle, real restart durability and cross-replica consumption through the shipped door UNVERIFIED. **NOT MET.** |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | cross-tenant, payload-change, scanner-GET (matching and missing header), malicious-input, CSRF-refusal and wrong-identity-as-non-oracle cases pass; **door trusts the self-asserted identity header; weak-factor assurance and end-to-end cancellation through the shipped door unwired**; Entra/Google provider environments UNVERIFIED. **NOT MET.** |
| AC3 preserve internal HITL regression | **VERIFIED locally**: 963 durable-runs (+PG legs 13 of 14), 169 Hive HITL/interaction, 39 approval-pin/fail-closed passed at this head; `test_internal_hitl_regression_stays_out_of_reach_of_the_external_door` green. |
| AC4 exact SHA + CI/UAT evidence | Exact implementation SHA `74cd849000` and this review head published in `docs/testing/issue-2724-*.md`; `issue-2724-certification-evidence.json` honestly records `exit_ready=false`, `candidate_sha=null`, per-criterion blockers; gate wired in `.github/workflows/quality.yml`. **Hosted CI results and deployed UAT UNVERIFIED from this lane. PARTIAL.** |
| DoD merged production path, AC-by-AC evidence, no parallel authority | **NOT MET**: gate `--gate` exits 1 (`certified=false`); startup wires the in-memory store; canonical continuation unwired from the settle seam. No parallel authority observed: `Goal -> Graph -> Run -> NodeRun -> Attempt` untouched; `quality/*.json` unchanged vs develop base. |

## Repairs that stand (unchanged from the prior round, re-verified)

(a) neutralize the `close #2724` sequence in `74cd849000`'s message before
integration; (b) wire a verified-principal consumer into the external door;
(c) provide a durable `InteractionInviteStore` implementation at startup;
(d) drive canonical NodeRun settlement from the gateway seam; (e) make
forwarded-link impersonation, store-restart reconstruction and PG independent
multi-hop branch progress pass strict; then executed provider/deployed CI/UAT
evidence at the candidate SHA.

No tests, no inventory deltas, no ledger/grant/workflow edits were made this
round; the only tree change is this note.

Progress: checked=1 issue, done=0 (repair list re-confirmed), skipped=0,
errors=0 unexpected.
