# Issue #2724 — focused independent validation at 0bc1756f50

## Frozen scope and salvage

- Assigned issue: #2724 only. Re-verified head:
  `0bc1756f5091e1180d203cf9566c0db3a129e82a` (the prior round's docs commit over
  tested candidate `c4d36ae8914a7fe905a844d3264ebb1931d2ff11`; no product-code
  delta); supplied develop base: `a221778486f2d5238cb30a357b1626c147922b29`.
- Job snapshot: `/home/dev/maistro/jobs/dda5436ec3eb40a9aeee56ec83c73668/dispatch-context.json`
  (captured 2026-12-09T06:33Z). Prior result read from job
  `c9242f4a0a9f4e4ba11d9c7ea105af94`; its claims were not adopted as verification —
  every decisive check below was re-executed fresh at this exact head.
- Incoming worktree clean at the exact assigned head; nothing to salvage.
- This round's job directory again shipped **no** driver `check-*.log` files, so
  no driver result could be verified from logs.

## Previous-block resolution (incoming "worker requested attention: BLOCKED")

- Re-diagnosed live, not inherited: `git fetch origin` shows `origin/develop`
  **unchanged** at `a221778486f2d5238cb30a357b1626c147922b29`; merge-base equals
  `origin/develop`; lane **72 ahead / 0 behind**; tree clean. **Not a develop
  sync conflict** — no merge to make.
- The BLOCKED is the standing upstream-dependency hold reasserting itself:
  the 06:33Z dispatch snapshot shows all nine prerequisite issues (#2705, #2706,
  #2707, #2712, #2713, #2719, #2720, #2721, #2722) still **open**, none of the
  27 open PRs implements A2 (#2706) or A8 (#2721), and hosted CI/UAT plus
  deployed-provider evidence remain unreachable from this lane (no GitHub
  mutations permitted; no deployed Entra/Google environment). Building A2/A8
  here would breach the issue's no-parallel-authority DoD boundary.

## Fresh battery at this exact head (all `uv run`; pytest paths scoped)

| Command | Result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py` (CI-exact, quality.yml:2565) | exit **0** — ADMISSIBLE, landed=9/9, missing=none, certified=False, at this exact SHA |
| same, `--require-admissible` | exit 0 |
| same, `--gate` | exit **1** (certified=False) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **263 passed, 2 xfailed** (two-file subset alone: 105 + 19 passed, 2 xfailed — the documented pack is the four-file command) |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q` | exit **1**, exactly **2 failed**: `[reveal]` and `[settlement]` forwarded-token impersonation nodes; 19 passed including the forged-token anti-vacuity control (404, zero settlements) |
| `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2724 MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q` | **12 passed, zero skipped** against real PostgreSQL (container `maistro-test-2721-pg`, port 5434; DB `alembic_version` = `076` = tree head `alembic/versions/076_referral_attribution.py`) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **1002 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | pass / pass (7943 files) |
| `python scripts/check-suite-inventory.py` (CI-exact, ci.yml:787) | pass, 21 suites match; no duplicate evidence |
| `python scripts/check-doc-links.py` (quality.yml:1421) / `python scripts/check-merge-markers.py` (ci.yml:105) | pass / pass |
| `git diff --numstat a221778486 HEAD -- quality/` | empty — no quality-ledger or grant edits |

Boundary sources re-read verbatim at this head: `X-External-Identity` header
trust at `packages/maistro-server/src/maistro_server/api/interactions.py:63`
with `identity = x_external_identity` at `:361` (external view) and `:404`
(external settle); process-local `InMemoryInteractionInviteStore` composed at
`packages/maistro-server/src/maistro_server/main.py:798`.

## Acceptance disposition

- AC1 no-account / branches / restart / replay / race / revoked / forwarded:
  partially proven locally (263 passed), but the forwarded-link
  fail-safely requirement **fails in the shipped boundary** (`--runxfail`
  red run above), and restart/race vectors wait on the A8 durable store —
  production proof UNVERIFIED.
- AC2 adversarial matrix: cross-tenant, payload change, scanner GET, malicious
  input covered green; wrong identity strictly failing as the documented xfail;
  weak factor / cancellation pending A2/A8 — partial, UNVERIFIED as production
  proof.
- AC3 internal HITL regression preserved: PROVEN fresh (1002/76/4 + gateway 31
  + hive-conductor 169).
- AC4 exact SHA + CI/UAT evidence: exact SHA `0bc1756f50…` published in
  `docs/testing/issue-2724-current-attempt.md` with this fresh local battery;
  hosted CI/UAT and deployed-provider E2E UNVERIFIED from this lane.
- DoD merged production path: composition preflight ADMISSIBLE 9/9 is
  preflight only, certified=False; A2 #2706 and A8 #2721 open upstream with no
  implementing PR — UNVERIFIED.

Verdict: BLOCKED on the standing upstream-dependency hold, unchanged from the
prior round; not a sync conflict. No test additions this round (docs-only), so
no inventory delta is claimed and `quality/` is untouched.
