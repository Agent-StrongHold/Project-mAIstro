# #2724: verifier/writer round at `66ca6b2a89` — full battery reproduces, blockers stand

**BLOCKED — not certification or integration approval.** Exact tested commit:
`66ca6b2a899d72a6de6a2aaf9ee896da82be8e77` (the lane head; a docs-only
increment over `8e703205c6` — `git show --stat 66ca6b2a89` touches only
`docs/testing/issue-2724-current-attempt.md`). Job:
`43cd8497b31c4c2c91b63738de68e707`. The worktree entered clean at the assigned
head; nothing was reset, salvaged or discarded, and no test or production file
changed in this round.

## Incoming-blocker diagnosis

- The incoming block was **not a develop sync conflict**: `origin/develop` was
  re-fetched live and is still `47fe63e702418cf271e00f80511f27ace619173c`;
  the lane is 106 ahead / 0 behind and the merge base equals the develop tip.
  No merge was needed.
- The job directory shipped **no `check-*.log` files** (checked first; the
  driver premise was empty — only `dispatch-context.json`, `events.jsonl`,
  `manifest.json`, `prompt.txt`, `state.json`), so every command below was
  executed by the writer instead of trusting prior pass counts.
- Dispatch snapshot (captured 2026-12-09T22:02Z): issue #2724 open, no native
  sub-issues and no `blocked_by` links, all nine prerequisites
  (#2705 #2706 #2707 #2712 #2713 #2719 #2720 #2721 #2722) still **open**,
  26 open PRs with **no A2/A8 PR**, `linked_pr_heads` empty, bot markers only.
  No new human evidence.
- Blocker sites re-read first-hand at this SHA:
  `packages/maistro-server/src/maistro_server/api/interactions.py`
  `external_view`/`external_settle` still assign
  `identity = x_external_identity` (the self-asserted `X-External-Identity`
  header), and
  `packages/maistro-server/src/maistro_server/main.py:798` still composes
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())` while the
  only `InteractionInviteStore` implementation under `packages/*/src` is the
  in-memory one at `maistro/interactions/store.py:106` — A2 #2706 and
  A8 #2721 remain absent.

## Fresh executed validation (all commands `uv run`, this tree)

| Command | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0, **ADMISSIBLE**, `certified=false`, `landed=9/9`, report sha = this head |
| same script, `--gate` | **exit 1**, certification refused (`ADMISSIBLE 9/9` preflight, not a deployed-system or real-PG run) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **314 passed, 4 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q` | **exit 1, exactly 4 failed, 22 passed** — `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]`/`[settlement]`, `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`, `TestAC1DurableStoreRaceRequirement::test_concurrent_settles_race_stays_single_winner_on_a_suspending_store` |
| impersonation failure substance | probe log records `path = '/v1/interactions/external/view', accepted_status = 200` and `path = '/v1/interactions/external/settle', accepted_status = 201` — a forwarded token plus only a copied contact is accepted by the shipped door (real behavior, not a setup failure) |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q` with `MAISTRO_REQUIRE_PG_LEGS=1` and `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721` | **12 passed, 0 skipped**; container `maistro-test-2721-pg` up, SQL-queried `alembic_version` **076** = tree `alembic/versions/076_referral_attribution.py` |
| same path, `MAISTRO_REQUIRE_PG_LEGS=1`, DSN unset | **12 errors, exit 1** — the fail-loud guard holds (a required leg cannot silently skip) |
| core HITL set (`graph/durable_runs`, `capabilities/test_durable_hitl_approval.py`, `graph/nodes/test_human_verdict_fail_closed.py`, `tests/interactions`, `maistro-server/tests/api/test_interactions_gateway_2719.py`) | **1074 passed, 76 skipped, 4 xfailed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | both exit 0 |
| `check-suite-inventory.py`, `check-doc-links.py`, `check-merge-markers.py`, `check-backlog-consistency.py`, `check-test-duplicates.py`, `check-contract-markers.py` (CI's no-arg invocations) | each exit 0 |
| `git diff --numstat origin/develop -- quality/` | **0 rows** — the per-identity ledgers are untouched vs develop |
| `git status --porcelain` | empty — the worktree stayed clean throughout |

## Acceptance disposition

Unchanged from the `8e703205c6` audit, re-proven at this SHA: AC1/AC2 are
**PARTIAL / BLOCKED** (the A2 impersonation pair, A8 reconstruction probe and
race requirement fail for the recorded real behaviors under `--runxfail`;
independent-branch progress and cross-replica safety through the shipped HTTP
door remain **UNVERIFIED**; the real-PG replica leg proves the library seam
only); AC3 is locally verified for the selected regressions (skips and xfails
not counted as passes); AC4 publishes the exact tested SHA here and via the
gate report while hosted CI/UAT and deployed provider evidence remain
**UNVERIFIED**. Definition of done is **NOT MET** — the gate refuses
certification (`--gate` exit 1, `certified=false`).

Verdict: **BLOCKED** on A2 #2706 verified identity, A8 #2721 durable invite
store, and AC4 hosted CI/UAT evidence. Certification cannot complete until the
upstream prerequisite composition lands; no production code, `scripts/`, or
`quality/` ledger was touched this round.
