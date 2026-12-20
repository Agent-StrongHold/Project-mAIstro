# Independent verification at `d33ea55dd667` — full battery reproduces, NEEDS-REPAIR stands

Verify job `0a5bef2cff904d888eff265c02314603` (lane L2724, phase verify, review=true).
This round resolves the prior block's "worker requested attention: NEEDS-DEEP-REVIEW"
by executing the deep review itself: the driver-supplied `check-*.log` files were
inspected (uv sync ok; ruff check pass; ruff format --check pass; DSNless interaction
pack 52 passed / 29 skipped; suite inventory core 20859 ok and server 911 ok), the
prior round's claims were not trusted, and every acceptance criterion was re-derived
from the issue body and re-executed against reachable production behavior at the
exact head `d33ea55dd6671135bffef4eae3a72b564a244646` (develop base `47fe63e7`).

## Executed battery (scratch PostgreSQL `maistro_verify_2724` on `maistro-test-2721-pg:5434`, `MAISTRO_TEST_DATABASE_URL` + `MAISTRO_TEST_PG_DSN`, `MAISTRO_REQUIRE_PG_LEGS=1`; alembic head `077` confirmed by SQL)

| Command (after `uv run`) | Result |
| --- | --- |
| `pytest tests/migrations/{test_goal_installed_base_upgrade,test_legacy_principal_ownership_live,test_capability_invocation_effect_index_migration}.py -q` | **13 passed** (baseline at `067f184480` was 11 failed / 2 passed) |
| `pytest tests/migrations -q` | **174 passed** |
| `pytest tests/test_external_interaction_production_vectors_2724.py -q` | 31 passed / 3 xfailed |
| same + `--runxfail` | **3 failed / 31 passed** — exactly `TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite` and `TestUnverifiedContactBoundary::test_forwarded_link_cannot_impersonate_recipient_by_header[reveal]` / `[settlement]` |
| gateway + pg invite store + pg branch requirements + pg settlement replicas + invite-store composition packs (driver's CI argv, PG legs required) | **80 passed / 1 xfailed** (multi-hop A8 continuation xfail) |
| `pytest tests/test_external_interaction_certification.py packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **184 passed** (internal HITL boundary green) |
| `python scripts/check-external-interaction-certification.py --json --gate` | exit 0 — **ADMISSIBLE, landed=9/9, missing=[], certified=false** at `d33ea55dd667` |
| `python scripts/check-external-interaction-certification.py` (preflight) | exit 0, exit_ready false |
| `python scripts/check-suite-inventory.py --suite tests` | ok — matches recorded inventory |

## Re-derived from code, not inherited

- Gap 1 (A2 #2706 / A6 #2719) OPEN: `packages/maistro-server/src/maistro_server/api/interactions.py:351-376` (view) and `:391-413` (settle) accept the self-asserted `X-External-Identity` header as the principal — no production consumer of `authenticate_external_principal` anywhere under `packages/*/src`.
- Gap 3 (A8 #2721) OPEN: `packages/maistro-core/src/maistro/interactions/gateway.py:203-233` — `settle` does `record_use` → `mark_settled` → `record_settlement` on the invite store only; no `DurableRunStore.submit_hitl_answer`, so the waiting NodeRun is never resumed.
- Gap 2 CLOSED at `2b58edd67e`: `packages/maistro-server/src/maistro_server/main.py:117-124` composes `PgInteractionInviteStore(spine_pool)` whenever the spine has a database; real-PG legs executed above prove restart/cross-replica/race/revocation behavior at the durable seam.

## Closure-keyword precondition (unchanged, recorded)

GitHub's matcher scans raw commit messages, so the negated `does not close #2724`
in `74cd849000` and the quoted substring in `f7a85c6ee8` / `d33ea55dd6` messages all
match `close #2724` on a merge/rebase integration of PR #2751 (squash merges expose
only the squash message; the PR body itself is refs-only "Refs #2724"). Rewording is
a history rewrite that moves descendant ledger-cited SHAs, so it stays an
integration precondition, not a lane action. Hosted CI re-run at the repaired head
and UAT/provider (Entra/Google) evidence remain UNVERIFIED from this lane.

## Verdict

**NEEDS-REPAIR stands** (issue-level, not branch-health): AC1 `independent_branch_progress`
and forwarded-link safety, AC2 `weak_factor` and end-to-end cancellation, AC4 hosted
CI/UAT evidence and the DoD "merged production path" are unmet and slice-owned
(#2706, #2719, #2721 — all open). No product code, ledger, workflow, or gate was
changed this round; the canonical `Goal -> Graph -> Run -> NodeRun -> Attempt` spine
is untouched.
