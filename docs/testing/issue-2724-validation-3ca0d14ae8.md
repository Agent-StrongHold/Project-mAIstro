# Issue #2724 — bounded writer verification at `3ca0d14ae8` (job `718de36b35ad4951a7910632ca7a6184`)

**Exact tested SHA: `3ca0d14ae8805e290c375c134a6bc1096422cca1`.**
The assigned worktree entered clean at that SHA; all prior implementation, gate
repairs, tests, inventory notes and handoffs are preserved. The prior round's
recorded BLOCKED was re-diagnosed live, not assumed: `git fetch origin` leaves
`origin/develop` at `47fe63e702418cf271e00f80511f27ace619173c`, merge-base equals
the develop tip, lane 96 ahead / 0 behind — the standing upstream-dependency hold,
not a sync conflict. No merge was needed or performed.

The job directory shipped no driver `check-*.log` files (verified by listing at
entry); every result below was executed fresh by this worker at the exact SHA
above. Logs: `/home/dev/maistro/jobs/718de36b35ad4951a7910632ca7a6184/validation/`.

## Blocker sites re-read first-hand (unchanged)

- `packages/maistro-server/src/maistro_server/api/interactions.py` — the external
  `view`/`settle` handlers assign `identity = x_external_identity` from the
  self-asserted header (A2/#2706 verified identity still absent upstream); the
  module docstring itself states the token is the only proof.
- `packages/maistro-server/src/maistro_server/main.py:798` — shipped composition
  still wires `InMemoryInteractionInviteStore()` (A8/#2721 durable store absent).
- Dispatch snapshot (16:17:08Z): all nine prerequisite issues open, zero linked
  PR heads, latest non-bot activity is the 15:39Z/16:17Z blocked markers.

## Fresh battery at this SHA (all `uv run`)

| Command | Result |
| --- | --- |
| `uv sync --locked --extra dev` | PASS |
| `python scripts/check-external-interaction-certification.py --json` | exit 0; **ADMISSIBLE, landed=9/9, certified=False** at this SHA; ledger `claims` empty |
| same, `--require-admissible` | **exit 0** (surface availability only) |
| same, `--gate` | **exit 1** (honest blocked ledger; not CERTIFIED) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **308 passed, 3 xfailed**; xfails are exactly the A2/A6 impersonation pair (`test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]`, `[settlement]`) and the A8 reconstruction probe (`test_restart_store_reconstruction_preserves_outstanding_invite`) |
| `TestUnverifiedContactBoundary --runxfail` | **exit 1, exactly 2 failed**: GET view **200** / POST settle **201** for a forwarded-token holder with only a copied contact header; forged-token controls **404** before the attack. Production accepts a self-asserted identity |
| `TestInviteReconstructionBoundary --runxfail` | **exit 1, exactly 1 failed**: previously usable invite **404** after gateway/store reconstruction while a fresh invite **200** (process-local store) |
| `MAISTRO_REQUIRE_PG_LEGS=1 MAISTRO_TEST_PG_DSN=…maistro_test_2724 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q` | **12 passed, 0 skipped** on container `maistro-test-2721-pg` (PG 18, port 5434); database alembic_version queried live = **076**, matching the tree's `alembic/versions/076_referral_attribution.py` |
| `pytest packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **31 passed** |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **963 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py -q` | **39 passed** (core HITL total with durable_runs = **1002 passed / 76 skipped / 4 xfailed**) |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | PASS / PASS (**7951 files**) |
| `check-suite-inventory.py --suite tests/` | exit 0 — 1 suite matches the recorded inventory (no tests added this round; no delta) |
| `check-doc-links.py` / `check-merge-markers.py` / `check-backlog-consistency.py` / `check-test-duplicates.py` | all exit 0 |
| `git diff origin/develop -- quality/` | **empty** — `quality/` untouched (no ledger/grant/baseline edit) |

## Acceptance disposition (unchanged, evidence refreshed)

| Criterion | Evidence / gap |
| --- | --- |
| AC1: no account, independent branches, restart/replay/race, revoked/forwarded links fail safely | **BLOCKED.** Local no-account reveal/settlement, replay refusal, revocation and forged-token negatives pass (pack, 308), and the real-PG settlement replicas prove canonical-store recovery/races — but forwarded-link impersonation succeeds (GET 200 / POST 201, A2) and outstanding invites are lost across store reconstruction (A8). Deployed multi-replica lifecycle **UNVERIFIED**; owned by #2706/#2721. |
| AC2: cross-tenant, weak factor, payload change, wrong identity, scanner GET, malicious inputs, cancellation | **BLOCKED.** Cross-tenant, payload-retargeting, wrong-contact, scanner-GET, malicious-shape and CSRF negatives pass locally; the wrong-identity vector fails in production by design (self-asserted header), and deployed weak-factor/provider certification is **UNVERIFIED**. |
| AC3: preserve internal HITL regression | **VERIFIED locally** at this SHA: 1002/76/4 core durable+HITL, 169 hive `hitl or interaction`, 31 gateway, 12/0 real-PG settlement legs. Hosted-check confirmation remains with CI. |
| AC4: exact SHA and CI/UAT evidence | Exact locally tested SHA `3ca0d14ae8805e290c375c134a6bc1096422cca1` published above with fresh logs. Hosted CI/UAT and deployed email/Entra/Google provider certification **UNVERIFIED** (no GitHub mutations permitted from this lane). |
| Definition of done | **BLOCKED.** Certification-only scope held: no feature implementation, no competing scheduler/store/event/authorization authority; `Goal -> Graph -> Run -> NodeRun -> Attempt` unchanged; `quality/` and the evidence ledger untouched. |

**Re-admission boundary unchanged:** A10 completes only when #2706 (verified
external identity) and #2721 (durable invite store) land upstream and hosted
CI/UAT evidence exists at a resolved candidate; the adversarial probes above
(`--runxfail`) are the executable proof that neither prerequisite is yet met.
An unchanged-head retry cannot alter this result.
