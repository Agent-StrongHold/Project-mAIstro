# #2724: verifier/writer round at `d2807d0d43` — full battery reproduces, blockers stand

**BLOCKED — not certification or integration approval.** Exact tested commit:
`d2807d0d43c9ed9cb1677f5768da9349c920a33f` (the lane head; also the fail-loud
PG-leg increment job `9c03edbeb34b46809d56a364178afd89` committed but did not
re-validate in a fresh writer round). Job:
`22474633dd004edcafd83baef57e84c8`. The worktree entered clean at the assigned
head; nothing was reset, salvaged or discarded, and no test or production file
changed in this round.

## Incoming-blocker diagnosis

- The incoming block was **not a develop sync conflict**: `origin/develop` was
  re-fetched live and is still `47fe63e702418cf271e00f80511f27ace619173c`;
  the lane is 103 ahead / 0 behind and the merge base equals the develop tip.
  No merge was needed.
- The job directory shipped **no `check-*.log` files** (checked first; the
  driver premise was empty), so every command below was executed by the
  writer instead of trusting prior pass counts.
- Dispatch snapshot (captured 2026-12-09T20:42:38Z): issue #2724 open, all
  nine prerequisites (#2705 #2706 #2707 #2712 #2713 #2719 #2720 #2721 #2722)
  still **open**, 26 open PRs with **no A2/A8 PR**, `linked_pr_heads` empty,
  and the 222nd-comment tail contains only `maistro-progress` bot markers
  (latest: job `9c03edb` blocked at 20:26:52Z). No new human evidence.
- Blocker sites re-read first-hand at this SHA:
  `packages/maistro-server/src/maistro_server/api/interactions.py`
  `external_view`/`external_settle` still assign
  `identity = x_external_identity` (the self-asserted header; the view at
  line ~361 and the settle path at ~404), and
  `grep -rn authenticate_external_principal packages/*/src` returns **0**
  references — A2 #2706 remains unwired. `main.py:798` still composes
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())` and the only
  `InteractionInviteStore` implementation under `packages/*/src` is the
  in-memory one at `store.py:106` — A8 #2721 remains absent.
- ADR statuses unchanged: ADR-081426-1f7c, ADR-082826-d9f5, ADR-083026-6c72
  and ADR-090726-9a4e are **Accepted** (binding); ADR-120826-b7f4 is
  **Proposed** (no overriding authority). Certification therefore must not
  work around the missing identity or persistence prerequisites.

## Fresh executed validation (all commands `uv run`, this tree)

| Command | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0, **ADMISSIBLE 9/9**, `certified=false`, `candidate_sha=null`, sha = tested commit above |
| same script, `--gate` | **exit 1**, certification refused |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **314 passed, 4 xfailed** (matches the prior round at this head) |
| `pytest tests/test_external_interaction_production_vectors_2724.py -v` | the 4 xfails are exactly `TestUnverifiedContactBoundary[reveal]`, `TestUnverifiedContactBoundary[settlement]`, `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`, `TestAC1DurableStoreRaceRequirement::test_concurrent_settles_race_stays_single_winner_on_a_suspending_store` |
| `pytest <those four boundary classes> --runxfail -q` | **exit 1, exactly 4 failed** for the recorded behaviors — forwarded token with only a copied contact header gets the door's GET 200 / POST 201, a replaced store loses the outstanding invite, a suspending store admits concurrent settlements — not collection/setup failures |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -x -q` with `MAISTRO_REQUIRE_PG_LEGS=1` and `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721` | **12 passed, 0 skipped**; container `maistro-test-2721-pg`, SQL-queried `alembic_version` **076** = tree `alembic/versions/076_referral_attribution.py` |
| same path, `MAISTRO_REQUIRE_PG_LEGS=1`, DSN unset | **12 errors, exit 1** — the `d2807d0d43` fail-loud guard holds (a required leg can no longer silently skip) |
| same path, both variables unset | **12 skipped, exit 0** (ordinary laptop condition unchanged) |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **1074 passed, 76 skipped, 4 xfailed** (AC3 internal-HITL set) |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | both exit 0 |
| `check-suite-inventory.py`, `check-doc-links.py`, `check-merge-markers.py`, `check-backlog-consistency.py`, `check-test-duplicates.py`, `check-contract-markers.py` | each exit 0 |
| `git diff --numstat origin/develop -- quality/` | empty — the per-identity ledgers are untouched vs develop |
| `git diff --check` | exit 0 |

## Acceptance disposition

1. **AC1 PARTIAL / BLOCKED:** no-account, replay, revocation and single-process
   race refusal shapes execute green (pack above); copied-header forwarding
   still succeeds against the door and store reconstruction still loses
   outstanding invites (the two A2/A8 xfail pairs, proven live under
   `--runxfail`). Independent-branch progress and cross-replica safety through
   the shipped HTTP door remain **UNVERIFIED**; the real-PG replica leg proves
   the library seam only, on real PostgreSQL 12/0, not the deployed lifecycle.
2. **AC2 PARTIAL / BLOCKED:** cross-tenant, payload-change, wrong-identity,
   scanner-GET and malicious-input refusal shapes execute green; weak-factor
   enforcement stays **BLOCKED** because the door trusts the self-asserted
   `X-External-Identity` header with zero `authenticate_external_principal`
   references, and exact-payload signing plus end-to-end cancellation through
   the deployed door remain **UNVERIFIED**.
3. **AC3 locally verified for the selected regressions:** fresh core/server
   and Hive results above. Skips and xfails are not counted as passes; no
   hosted CI claim is made.
4. **AC4 PARTIAL:** the exact tested SHA is published here and by the gate
   report; hosted CI and deployed email → Entra/Google → scoped UI → policy
   signing → canonical continuation UAT remain **UNVERIFIED**. No deployed
   provider environment or hosted evidence was supplied to this round, and no
   GitHub mutation is permitted from this lane.
5. **DoD NOT MET:** the surface preflight is ADMISSIBLE, the strict gate
   exits 1, `exit_ready` stays `false`, `candidate_sha` stays `null` and the
   ledger claims stay empty. No production code, `scripts/` or `quality/`
   ledger changed in this round.

No tests changed in this round, so no suite-inventory delta note is required.
**Next:** re-admit certification only after #2706 verified-identity
integration and #2721 durable invite/canonical-continuation composition
materially change, then produce deployed-provider and hosted CI/UAT evidence.
Repeating unchanged-head certification cannot repair these prerequisites.
Checked 1 issue; certified 0; skipped 0; unexpected validation failures 0.
