# #2724 — verifier/writer round at `59ff19ff2c`: deep review executed, prior claims reproduced, NEEDS-REPAIR stands

**Verdict: NEEDS-REPAIR. This is not production certification or integration
approval, and no issue-closure claim is made.**

Tested candidate: `59ff19ff2c1c4b260a0ff3f81ce2f63dd8d8d7bf` (lane head, the
exact assigned commit; the implementation under review remains `74cd849000db8224b752dcbbabaaf03d074c65f4`,
one docs commit below). Develop base `47fe63e702418cf271e00f80511f27ace619173c`.
Job: `84606ac9852a4bc88b32f81f76040d8a`. The recording commit changes only the
documentation file this report lives in. Incoming directive: resolve the prior
NEEDS-DEEP-REVIEW request by independently re-deriving acceptance; do not
assume earlier verification claims. The driver supplied five `check-*.log`
files this round, and every acceptance-relevant battery below was also
re-executed by this reviewer at the exact head. Worktree entered clean.

## New finding: premature GitHub closure keyword in the repair commit

Commit `74cd849000` (the race-repair implementation) ends its message body with
"this commit does not close #2724". GitHub's auto-closure matcher does not
understand negation: the substring `close #2724` matches the closing-keyword
pattern (`close`, `closes`, `fix`, `fixes`, `resolve`, `resolves`, …) and is
applied when commits reach the default branch via merge. Merging this PR as-is
would therefore auto-close #2724 before independent certification exists. The
PR body itself is clean (`Refs #2724`, no closing keyword). **Required before
integration:** reword the commit message (or the squash message) to remove the
`close #2724` sequence — e.g. "this commit does not close out issue #2724" is
insufficient; the word `close` must not immediately precede the issue
reference. Recorded here because this verifier lane may not rewrite history.

## Driver-supplied deterministic checks (this round had them)

`check-0` uv sync resolved/checked cleanly; `check-1` ruff passed ("All checks
passed!"); `check-2` format clean (7986 files); `check-3` pytest 49 passed /
14 skipped; `check-4` suite inventory matched (one suite). Independently
re-confirmed below plus the gates the driver did not run.

## Independent re-execution at `59ff19ff2c` (all `uv run`)

| Command | Observed result |
| --- | --- |
| `pytest tests/test_external_interaction_certification.py -q` | **153 passed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q` | **31 passed, 3 xfailed** |
| same, `--runxfail` | **3 failed / 31 passed**: reconstruction loss (`TestInviteReconstructionBoundary`), forwarded-link impersonation `[reveal]` and `[settlement]` (`TestUnverifiedContactBoundary`) — the writer's honest strict-failure record reproduces exactly |
| `pytest packages/maistro-core/tests/interactions/test_gateway_2719.py -q` | **49 passed** (incl. the 8 new `TestGuardedInviteConsumption` cases: closed/exhausted refusal without mutation, concurrent budget, revocation-after-resolve, delayed `mark_settled` cannot overwrite revocation) |
| real PG `maistro-test-2721-pg` (127.0.0.1:5434) via `MAISTRO_TEST_PG_DSN`: `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py packages/maistro-core/tests/runs/test_pg_external_human_branch_requirements_2724.py --runxfail -q` | **1 failed / 13 passed** — `multi-hop-requirement` independent-branch progress still fails strict; single-hop control and all replica/crash/forgery/deadline cases pass |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **963 passed, 76 skipped, 4 xfailed** (the 76 skips are the PG legs; executed with DSN in the row above) |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** |
| `python scripts/check-external-interaction-certification.py --json --gate` | **exit 1**; `admissible=true`, `certified=false`, verdict ADMISSIBLE (fail-closed on closure, as recorded) |
| same, `--require-admissible` | **exit 0** (re-admission condition now met; admissible is not certified) |
| `python scripts/check-suite-inventory.py --suite tests/` | PASS — 7544 collected node IDs, 0 duplicate evidence |
| `python scripts/check-merge-markers.py` / `python scripts/check-doc-links.py` | PASS / PASS |
| `git diff --stat 47fe63e7..HEAD -- quality/ tests/fixtures/ci_quality_obligations.json` | `quality/*.json` **unchanged**; only the CI-obligations fixture gained the A10 gate hash (wiring test, legitimate) |

Test-sensitivity of the race repair was checked structurally: the ten
guarded-consumption cases assert exact winner/audit/use counts, uniform 404
losers and no-budget-extension through a suspending store, not wall-clock
timing; the writer's in-process mutation run (all ten fail with the original
`record_use`/`mark_settled` methods, job `b6702359…` log `guard-mutation.log`)
is consistent with the contract documented in the strengthened store docstring.

## Production wiring gaps re-confirmed at this head (source, not inherited)

1. **Self-asserted external identity.** `packages/maistro-server/src/maistro_server/api/interactions.py:352`
   — `external_view` compares the plain `X-External-Identity` header string to
   the invite's stored identity; no Entra/Google verification consumer exists
   on this door (`authenticate_external_principal` remains unconsumed outside
   tests).
2. **In-memory invite store in shipped startup.** `packages/maistro-server/src/maistro_server/main.py:798`
   wires `InMemoryInteractionInviteStore()` — not durable across restart/replicas.
3. **Settlement does not resume the waiting NodeRun.** `packages/maistro-core/src/maistro/interactions/gateway.py`
   `settle` (`:169`) records an invite-store settlement and returns; no
   canonical graph-continuation call from this path.

## Acceptance disposition at the reviewed head

| Criterion | Executed evidence / remaining gap |
| --- | --- |
| AC1 no account, independent branches, restart/replay/race, revoked/forwarded fail safely | Guarded consumption/replay/revocation cases pass locally (49 gateway + vectors). **Forwarded-link impersonation fails strict; store-restart reconstruction fails strict; PG independent multi-hop branch progress fails strict.** Deployed no-account verified lifecycle, restart durability and cross-replica consumption UNVERIFIED. **NOT MET.** |
| AC2 cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | Local tenant/interaction binding, wrong-header identity, scanner GET, malicious-shape and refusal-state cases pass. Door accepts self-asserted identity; exact-payload signing and canonical cancellation through the shipped door UNVERIFIED. **NOT MET.** |
| AC3 preserve internal HITL regression | **VERIFIED**: 963 durable-runs (+PG legs), 169 Hive HITL/interaction, 39 approval-pin/fail-closed verdict tests passed at this head. |
| AC4 exact SHA + CI/UAT evidence | Exact implementation SHA `74cd849000` and review head `59ff19ff2c` published. Hosted CI/UAT, deployed email and Entra/Google provider environments UNVERIFIED. **PARTIAL.** |
| DoD merged production path, AC-by-AC evidence, no parallel authority | **NOT MET**: strict certification gate exits 1 (`certified=false`); startup still wires the in-memory store; canonical continuation unwired. No parallel authority observed: `Goal -> Graph -> Run -> NodeRun -> Attempt` untouched; `quality/*.json` unchanged vs develop base. |

## Resolution of the prior block

The prior NEEDS-DEEP-REVIEW request is resolved: this deep review re-derived
acceptance from the issue text and re-executed every acceptance-relevant
battery; **every prior-round claim reproduced** (no drift found). The concrete,
enumerated repairs stand: (a) neutralize the `close #2724` sequence in
`74cd849000`'s message before integration; (b) wire a verified-principal
consumer into the external door; (c) provide a durable `InteractionInviteStore`
implementation at startup; (d) drive canonical NodeRun settlement from the
gateway seam; (e) make forwarded-link impersonation, store-restart
reconstruction and PG independent multi-hop branch progress pass strict; then
executed provider/deployed CI/UAT evidence at the candidate SHA. No tests or
inventory deltas were added this round; no ledger, grant or workflow edits.

Progress: checked=1 issue, done=0 (one finding recorded), skipped=0,
errors=0 unexpected.
