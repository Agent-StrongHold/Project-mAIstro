# #2724 — verifier/writer round at `97c98f37dd`: stale blocker premise resolved

**Verdict: NEEDS-DEEP-REVIEW (not BLOCKED). This is not production certification
or integration approval, and no claim is made.**

Tested candidate: `97c98f37dd1e5b6063edb8ba841363ce8f47e484` (lane head).
Job: `2f7248f432ad4ee185dc93fe3791e201`. The recording commit changes only the
three documentation files this report lives in; it is not the tested SHA.
Incoming directive: resolve the previous round's BLOCKED. It was **not** a
develop sync conflict — `origin/develop` is still exactly `47fe63e7` and the
lane is ahead-only — so the conflict remedy did not apply; the resolution
below is evidence instead.

## What this round resolved

The prior round's blocker statement — "A2 #2706 verified identity and A8 #2721
durable invite store as unlanded upstream prerequisites, open upstream with no
implementing PR" — is **stale at this base**, and this round corrects it in the
certification ledger:

1. **The prerequisite feature merges ARE landed.** `git log origin/develop`
   shows the epic #2703 WIP merges as ancestors of the lane base
   `47fe63e702418cf271e00f80511f27ace619173c`:
   - `8f3cf4fde3` — WIP [M3][A2] (#2742), carrying `feat(auth): support Google
     OIDC and non-member external principals (#2706)`: `maistro/auth/google.py`,
     `authenticate_external_principal` in
     `packages/hive-conductor/backend/services/oauth_login.py`, ADR/SPEC
     amendments, 718-line external-principal test file.
   - `264f637d84` — WIP [M3][A8] (#2744), carrying the #2721 durable-graph
     continuation work (`authoritative_fold.py`, `executor.py`, `stores.py`,
     `test_pg_external_settlement_replicas.py`).
   - `e29e242176` — WIP [M3][A4] (#2737), carrying #2713's one-time invitation
     lifecycle (`services/interaction_invitations.py`,
     `routes/interaction_access.py` preview/redeem).
   - A1 `1c4572cbae` (#2739), A3 `8e65d01626` (#2740), A5 `41bf01a904` (#2747),
     A7 `deb46ae383` (#2746), A9 `a221778486` (#2738) — all present.
   The gate independently confirms this: **ADMISSIBLE, landed=9/9, missing=[]**
   at this SHA (CI-exact invocation `uv run python
   scripts/check-external-interaction-certification.py` exits 0 with every
   criterion EXECUTABLE — "all prerequisite surfaces landed; execute the pack
   to certify").
2. **What remains unlanded is wiring, not a slice**, and it is now precisely
   enumerated (code inspection, this head):
   - `packages/hive-conductor/backend/services/oauth_login.py:632` defines
     `authenticate_external_principal`; `grep -rn packages/ --include=*.py`
     excluding tests finds **zero production consumers**. The maistro-server
     door trusts the self-asserted `X-External-Identity` header
     (`packages/maistro-server/src/maistro_server/api/interactions.py`), and
     the A4 redeem door resolves recipient bindings only from an
     already-authenticated **member's** identity links
     (`packages/hive-conductor/backend/routes/interaction_access.py`
     `_verified_recipients` → `verified_identity_links(principal.actor_id())`),
     so a non-member cannot carry a verified identity through any shipped door.
   - `packages/maistro-core/src/maistro/interactions/store.py` holds the
     protocol (`:34`) and the in-memory reference (`:106`) only; startup wires
     the process-local store (`packages/maistro-server/src/maistro_server/main.py:798`).
   - `packages/maistro-core/src/maistro/interactions/gateway.py` `settle`
     records a settlement and never reaches `DurableRunStore.submit_hitl_answer`
     (zero references in the file), so the shipped door cannot resume the
     waiting NodeRun and independent-branch progress stays a strict PG
     requirement failure.
3. **The ownership boundary is documented in the shipped wiring itself.**
   `packages/maistro-server/src/maistro_server/main.py:786-791`: "settlement
   state across restart and replicas belongs to the canonical settlement slice
   (#2721, epic #2703 slice 5) with the multi-replica proof in #2724 (slice 7).
   Until that store lands …". Slice 7 (this lane) is chartered "No new feature
   scope; proves the shipped composition" (`docs/planning/epic-2703-slices.md`),
   so implementing the glue here would cross the boundary the code documents —
   this is a slice-ownership decision, escalated rather than taken unilaterally.
   Note the boundary that does *not* apply: routing settlement through
   `DurableRunStore.submit_hitl_answer` is the canonical seam, not a parallel
   authority; the blocker is ownership, not the no-parallel-authority rule.

## Executed commands (all `uv run` from the worktree root)

The driver supplied **no `check-*.log` files** (job directory held only
dispatch/manifest/state/event files), so every result below was executed by
this writer. PG commands set `MAISTRO_REQUIRE_PG_LEGS=1` and
`MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721`
(container `maistro-test-2721-pg`, PG 18, confirmed running; a first attempt
with a `postgresql+asyncpg://` scheme was rejected by asyncpg with
`invalid DSN … got 'postgresql+asyncpg'` and was re-run with the plain scheme).

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2567) | exit 0 — honest pass while nothing is claimed; report: ADMISSIBLE landed=9/9, every criterion EXECUTABLE |
| `python scripts/check-external-interaction-certification.py --json` | verdict ADMISSIBLE, certified=false, counts {absent:0, landed:9, partial:0} |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **321 passed, 4 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | **4 failed, 29 passed** — the same four strict requirement failures (suspending-store race, invite reconstruction, forwarded-contact impersonation [reveal] and [settlement]) |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py -q` (real PG) | **13 passed, 1 xfailed, zero skipped** |
| `pytest packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q` (real PG) | **1 failed, 1 passed** — multi-hop independent-branch requirement reproduces; single-hop control passes |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **1074 passed, 76 skipped, 4 xfailed** (AC3 internal HITL regression) |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | clean / 7982 files already formatted |
| `check-{suite-inventory,doc-links,merge-markers,backlog-consistency,test-duplicates,contract-markers}.py` | all six exit 0 |
| `git diff --check`; `git diff --numstat 47fe63e7… HEAD -- quality/` | clean; **quality/ ledgers unchanged** |

## AC-by-AC disposition at `97c98f37dd`

| Criterion | Evidence | Status |
| --- | --- | --- |
| AC1 no account; branches; restart/replay/race; revoked/forwarded fail safe | no_account/replay/revoked/expired/race vectors pass; impersonation + reconstruction + suspending-store requirement nodes fail strict under `--runxfail`; real-PG replicas 13 passed, multi-hop independence fails strict | **BLOCKED** on the three wiring gaps; hosted deployment UNVERIFIED |
| AC2 cross-tenant, weak factor, payload, wrong identity, scanner, malicious, cancellation | cross_tenant/payload_change/wrong_identity/scanner_get/malicious_input/CSRF/refusal-state vectors pass; weak_factor needs verified principal + assurance at the door; cancellation end-to-end needs settle→NodeRun | **BLOCKED** on the same wiring gaps |
| AC3 internal HITL regression | core/server 1074 passed / 76 skipped / 4 xfailed; Hive 169 passed; #2405 pin intact | **EXECUTABLE**, locally green |
| AC4 exact SHA and CI/UAT evidence | exact SHA and full battery published here and in `issue-2724-current-attempt.md`; hosted CI/UAT unreachable from this lane (no GitHub mutation, no deployed provider bed) | **UNVERIFIED** beyond local |
| DOD merged production path | gate refuses: exit_ready=false, claims empty; the three wiring gaps stand | **NOT MET** |

## Why NEEDS-DEEP-REVIEW and not BLOCKED

BLOCKED was the correct verdict while the premise read "prerequisites unlanded
upstream". That premise is false at this base: the gate itself reports every
prerequisite surface landed, and the remaining gaps are three enumerated,
code-verified wiring points whose slice ownership the shipped wiring documents.
Everything locally provable is green and reproduced at the exact head; what
remains is (a) an owner decision on who implements the glue — #2706/#2719
(verified principal at a door), #2721 (durable store and settle→continuation),
or an explicit re-charter of A10 — and (b) hosted CI/UAT evidence that no lane
worker can produce. That decision is above this lane's authority, so the round
escalates rather than re-asserts the old hold.

## Re-entry condition (supersedes the prior one)

1. An owner decision lands the glue: consume `authenticate_external_principal`
   at the external door, back `InteractionInviteStore` with a durable store,
   and reach `DurableRunStore.submit_hitl_answer` from settlement — each through
   the canonical seams named above.
2. The four strict requirement nodes turn green under `--runxfail`.
3. `exit_ready` flips with a fresh battery at the flip commit and hosted CI/UAT
   evidence is attached by the merge.

No production, test or ledger-grant file changed in this round; no inventory
delta is claimed (no tests added — `check-suite-inventory.py` green).
