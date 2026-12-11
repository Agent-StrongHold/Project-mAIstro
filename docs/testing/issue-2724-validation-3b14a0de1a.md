# #2724: verifier/writer round at `3b14a0de1a` — full battery reproduces, blockers stand

**BLOCKED — not certification or integration approval.** Exact tested commit:
`3b14a0de1a3a008a325b0efb2e8e911d20203915` (the lane head; a docs-only
increment over `2591dca300` — `git diff --stat 2591dca300 3b14a0de1a` touches
only `docs/testing/issue-2724-*.md`). Job:
`2086948e86ab4b2ab216f9e7a6cc4f59`. The worktree entered clean at the assigned
head; nothing was reset, salvaged or discarded, and no test or production file
changed in this round.

## Incoming-blocker diagnosis

- The incoming block ("worker requested attention: BLOCKED", prior job
  `43647aa741c8441190f0289a1c885421`) **died on a provider rate limit with
  zero work** (`result.json`: `failure_kind: rate_limited`, `checks: []`,
  agent_exit 0 after 17 s — weekly plan limit, resets 2026-12-10T14:21Z). It
  is **not a develop sync conflict**: `origin/develop` was re-fetched live and
  is still `47fe63e702418cf271e00f80511f27ace619173c`; the lane is
  **111 ahead / 0 behind** and the merge base equals the develop tip. No
  merge was needed or made.
- The job directory shipped **no `check-*.log` files** (checked first; the
  driver premise was empty — only `dispatch-context-receipt.json`,
  `dispatch-context.json`, `events.jsonl`, `manifest.json`, `prompt.txt`,
  `state.json`), so every command below was executed by the writer instead of
  trusting prior pass counts or the failed prior result artifact.
- Dispatch snapshot (captured 2026-12-10T00:01Z; issue last updated 23:45:22Z
  by the prior job's blocked marker): issue #2724 open, 238 comments all
  bot-authored (progress markers only), no native sub-issues, all nine
  prerequisites (#2705 #2706 #2707 #2712 #2713 #2719 #2720 #2721 #2722) still
  **open**, `linked_pr_heads` empty, no A2/A8 PR among the 26 open PRs. No new
  human evidence.
- Blocker sites re-read first-hand at this SHA:
  `packages/maistro-server/src/maistro_server/api/interactions.py`
  `external_view`/`external_settle` still trust the self-asserted
  `X-External-Identity` header (`:63` header constant; `:357` docstring
  "The token is the only proof of"), and `authenticate_external_principal`
  has **zero references** in `packages/*/src` (grep reproduced; it exists only
  in hive-conductor's separate `oauth_login.py` composition root);
  `packages/maistro-server/src/maistro_server/main.py:798` still composes
  `ExternalInteractionGateway(InMemoryInteractionInviteStore())`, and the
  only `InteractionInviteStore` implementation remains
  `packages/maistro-core/src/maistro/interactions/store.py:106`
  (`InMemoryInteractionInviteStore`). A durable PostgreSQL invite store
  (#2721) and verified provider identity (#2706) are still absent from the
  shipped composition.

## Fresh executed validation (all commands `uv run`, logs in job `validation/01-16`)

| Command | Observed result |
| --- | --- |
| `python scripts/check-external-interaction-certification.py --json` | exit 0, **ADMISSIBLE 9/9 landed** (missing=[]), `certified=false`, `sha` = exact tested SHA above |
| same script, `--gate` | **exit 1** (certification refused) |
| `pytest tests/test_external_interaction_certification.py tests/test_external_interaction_production_vectors_2724.py tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **314 passed, 4 xfailed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py --runxfail -q --tb=line` | **exit 1, exactly 4 failed / 22 passed**: `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` (GET `/v1/interactions/external/view` → **200**), `[settlement]` (POST `/v1/interactions/external/settle` → **201**) for a forwarded-token holder with only a copied contact header (forged-token control **404** before the attack), `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`, `TestAC1DurableStoreRaceRequirement::test_concurrent_settles_race_stays_single_winner_on_a_suspending_store` — real requirement failures, not setup/collection errors |
| `pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` with `MAISTRO_REQUIRE_PG_LEGS=1` and `MAISTRO_TEST_PG_DSN=postgresql://maistro:testpass@127.0.0.1:5434/maistro_test_2721` | **12 passed, zero skipped** on container `maistro-test-2721-pg`; `alembic_version` queried in-container = **076**, equal to tree `alembic/versions/076_referral_attribution.py` |
| fail-loud guard: `env -u MAISTRO_TEST_PG_DSN MAISTRO_REQUIRE_PG_LEGS=1 pytest packages/maistro-core/tests/runs/test_pg_external_settlement_replicas.py -q -rs` | **12 errors, exit 1** — the required PG leg fails loud, never a silent skip |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py packages/maistro-core/tests/graph/nodes/test_human_verdict_fail_closed.py packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **1074 passed, 76 skipped, 4 xfailed** |
| `pytest packages/hive-conductor/backend/tests -k 'hitl or interaction' -q` | **169 passed, 5250 deselected** |
| `ruff check .` / `ruff format --check .` | both exit 0 |
| `python scripts/check-suite-inventory.py` | exit 0 |
| `check-doc-links.py` / `check-merge-markers.py` / `check-backlog-consistency.py` / `check-test-duplicates.py` / `check-contract-markers.py` | each exit 0 |
| `git diff --numstat <develop base> HEAD -- quality/` (and vs `origin/develop`) | **empty — quality/ untouched** |

No prior-claim drift found this round: the 314/4 four-file figure, the 4
vectors requirement failures, the 12/0 PG leg at alembic 076, and the
1074/76/4 core figure all match the two most recent rounds exactly. The
plain `postgresql://` (not `postgresql+asyncpg://`) DSN form noted at
`2591dca300` was used directly and worked first try.

## Acceptance disposition (unchanged)

1. **AC1 PARTIAL / BLOCKED:** no-account, replay, revocation and single-process
   race checks execute; copied-contact forwarding is accepted (GET 200 / POST
   201) because identity is self-asserted, and store reconstruction loses
   outstanding invites (404 vs fresh 200). Real-PG canonical seam 12/0 passed,
   not an HTTP lifecycle. Deployed no-account flow, independent-branch
   continuation and HTTP cross-replica safety remain **UNVERIFIED**.
2. **AC2 PARTIAL / BLOCKED:** local cross-tenant, wrong-contact, scanner GET,
   malformed-input and CSRF checks execute; the payload-change case rejects
   interaction-ID retargeting but is **not exact-payload signing proof**.
   Deployed weak-factor, signed-payload, hostile-render and cancellation
   evidence remain **UNVERIFIED**.
3. **AC3 locally verified for the selected regressions:** fresh core/server
   1074/76/4 and Hive 169 above; skips/xfails are not passes; no hosted CI
   claim.
4. **AC4 PARTIAL:** exact tested SHA and local commands published here;
   hosted CI/UAT, deployed email → Entra/Google → scoped UI → policy signing →
   canonical continuation remain **UNVERIFIED**.
5. **DoD NOT MET:** surface preflight ADMISSIBLE 9/9 is not a certified
   lifecycle; strict gate exits 1 and the ledger keeps
   `certified=false`/`exit_ready` refused.

Only this note and a round section in `issue-2724-current-attempt.md` change;
no tests were added (no inventory delta required), no production code,
quality ledger, grant, execution authority or authorization path changed.

**Next:** re-admit certification after #2706 verified-identity integration and
#2721 durable invite/canonical-continuation composition materially change, then
run deployed-provider and hosted CI/UAT evidence. Repeating unchanged-head
certification cannot repair these prerequisites. Checked 1 issue; certified 0;
skipped 0 issues; unexpected validation failures 0 (the strict gate and the
four requirement probes fail exactly as recorded).
