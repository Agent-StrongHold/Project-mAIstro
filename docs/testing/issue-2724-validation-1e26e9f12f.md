# Issue #2724 — validation at 1e26e9f12f (A6 landed upstream; blocker narrows 0/9 → 7/9)

## Context

The previous round (f7f41b6769, evidence at 7e12143cc6) ended BLOCKED with the
re-admission condition "re-admit only when
`check-external-interaction-certification.py --require-admissible` exits 0"
(landed=0/9, missing=A1..A9). This round re-checked upstream state from the
fresh dispatch snapshot (captured 2026-12-08T15:06:52Z–15:07:05Z, 30 API calls)
before touching anything: all nine owning issues were still open, but the open-PR
list showed **no A6 PR** — because **A6 had landed**: `origin/develop` advanced
one commit to `72285adaf16d` = "WIP: [M3][A6] Implement external interaction
gateway with scoped non-member access (#2734)" (squash of PR #2734 / issue
#2719). The remaining eight A1–A5/A7–A9 PRs (#2739, #2742, #2740, #2737, #2747,
#2746, #2744, #2738) are all `state=open` against develop. The assigned job
directory again contained no driver `check-*.log` files; every check below was
executed locally this round.

## Develop sync (block-resolution step)

Merged `origin/develop` (72285adaf16d) into the lane as **1e26e9f12f** —
**ort strategy, zero conflicts** (the A6 commit touches only new
`maistro/interactions` / `api/interactions.py` files plus `main.py` wiring,
`quality/shipped-surface-truth.json`, and inventory notes; no overlap with lane
surfaces). The merged work is exactly the A6 slice: 3,015 insertions —
`packages/maistro-core/src/maistro/interactions/{model,store,gateway}.py`,
`packages/maistro-server/src/maistro_server/api/interactions.py`,
851+850 lines of gateway tests, shipped-surface matrix rows, and CORS
allow-list entries (`X-External-Identity`, `X-External-Request`).

## Blocker state at 1e26e9f12f67 (all evidence executed this round)

- `scripts/check-external-interaction-certification.py` (CI's exact invocation,
  [.github/workflows/quality.yml:2565](../../.github/workflows/quality.yml)):
  exit 0 with verdict **BLOCKED**, admissible=False, certified=False,
  **landed=7/9 missing=A5,A9** (was 0/9 at 7e12143cc6).
  - A6 (#2719) **landed**: route evidence `/interactions/external/settle`,
    `/v1/interactions/external/settle` — "reachable in the shipped composition".
  - A5 (#2707 communication adapters) and A9 (#2722 Workspace interaction
    management) remain **absent** — independently confirmed by grep over
    `packages/*/src` for their marker vocabularies (smtp/sendgrid/postmark/
    mailgun/CommunicationAdapter|Provider and WorkspaceInteraction/
    InteractionManagement/interaction-module|attention|projection): **0 files**.
  - A1, A2, A3, A4 are credited from the A6 slice's own implementation files
    (contract-marker co-occurrence policy, `external_interaction_certification.py`
    `source_evidence`). Substance check: A4's invitation lifecycle is real
    (`InteractionInvite`/`InteractionInviteStatus` ACTIVE/REVOKED/EXPIRED,
    `expires_at`/`is_expired()`, idempotent `revoke()`, hashed settlement
    storage); A3's exact-payload validation is enforced pre-settlement.
    **Caveat recorded for the certification pack:** A2's federated Entra/Google
    OIDC half has no independent implementation evidence — the interactions
    package contains zero `oidc`/`entra` matches; its "landed" state rides on
    "non-member" prose in the A6 gateway files. A2's owning issue #2706 (PR
    #2742) is still open upstream. When A10 executes the pack, AC2's
    `weak_factor` vector must exercise the real federated path, not the A6
    header-identity stand-in.
- `scripts/check-external-interaction-certification.py --require-admissible`:
  **exit 1** (`landed=7/9 missing=A5,A9`) — the re-admission condition from the
  previous round is still unmet, now pending A5 (#2707, PR #2747 open) and
  A9 (#2722, PR #2738 open). AC1 and DOD remain BLOCKED on A5 (+A9 for DOD);
  AC2 and AC4 are EXECUTABLE (chains complete) but not yet executed against
  shipped composition with real PostgreSQL, so the issue verdict stays BLOCKED.
- Independent composition probe (gate's own `resolve_composition` method:
  both product apps imported, resolved OpenAPI path sets): maistro-server
  **153 paths (was 149)** including **`/v1/interactions/external/settle`** and
  **`/v1/interactions/external/view`**; hive-conductor 283 paths, zero
  interaction routes. Gate and probe agree.
- The A10 gate step in CI remains green by design: the ledger honestly records
  `exit_ready: false` with per-criterion waiting rows.

## Executed validation

All commands `uv run`, executed locally at final SHA 1e26e9f12f; none inherited.

| Command | Result |
| --- | --- |
| `git merge origin/develop` | 1e26e9f12f, ort, zero conflicts |
| `python scripts/check-external-interaction-certification.py` (CI exact) | exit 0; verdict **BLOCKED**, landed=7/9 missing=A5,A9 |
| same, `--require-admissible` | **exit 1** as designed — re-admission still pending A5+A9 |
| `pytest tests/test_external_interaction_certification.py -q` | **85 passed** in 23.97s |
| `pytest tests/test_ci_quality_split.py tests/test_coverage_execution_topology.py -q` | **139 passed** (CI-obligation fixture hash for the A10 gate step intact) |
| `pytest packages/maistro-core/tests/interactions packages/maistro-server/tests/api/test_interactions_gateway_2719.py -q` | **72 passed** (the merged A6 upstream tests are green at this head) |
| `pytest packages/maistro-core/tests/graph/durable_runs -q` | **858 passed, 76 skipped, 4 xfailed** |
| `pytest packages/maistro-core/tests/graph/durable_runs packages/hive-conductor/backend/tests -k hitl -q` | **218 passed, 8 skipped** (AC3 preserved) |
| `pytest packages/maistro-core/tests/capabilities/test_durable_hitl_approval.py -q` | **13 passed** (#2405 pin) |
| `ruff check .` / `ruff format --check .` | PASS / PASS (7,820 files) |
| `python scripts/check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` (CI exact) | PASS: 1201 reviewed identities → 1201 findings, base 72285adaf16d |
| `python scripts/check-suite-inventory.py` | PASS: 21 suites match the recorded inventory |
| `python scripts/check-reachability.py` | PASS: 1591 production modules, 75 unreachable |
| `python scripts/check-reachability-dispositions.py` | PASS: 28 groups (29 CONNECT, 20 LIBRARY, 26 RETIRE) |
| `python scripts/check-merge-markers.py` | PASS: no conflict markers in any tracked file |
| `python scripts/check-shipped-surface-truth.py` | PASS: matrix complete (A6's +30 rows merged cleanly) |
| independent OpenAPI probe (resolved composition) | 153 maistro-server paths (+4, interaction routes present) + 283 hive-conductor paths |

## Verdict

The lane remains **BLOCKED** — the re-admission condition
(`--require-admissible` exit 0) still fails because A5 (#2707) and A9 (#2722)
are unmerged upstream (both owning issues open, PRs #2747/#2738 open in the
dispatch snapshot). The blocker is external to this lane: A10 is
certification-only per [the slice plan](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3069), so
implementing A5/A9 here would violate the slice plan and single-issue scope.
This round changed no lane code; it synced the landed A6 slice, re-executed the
full battery, updated the ledger's waiting rows to the narrowed blocker, and
published this record. Next re-admission trigger: `origin/develop` gaining
A5 and A9 (gate `--require-admissible` exit 0).
