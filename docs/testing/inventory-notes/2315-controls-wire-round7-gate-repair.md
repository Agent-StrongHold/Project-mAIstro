---
inventory-delta:
  packages/maistro-core/tests: +0
  packages/maistro-server/tests: +0
  packages/hive-conductor/backend/tests: +0
---

# #2315 — round 7: hosted-gate repair (contract markers, acceptance chain, dispositions truth)

Repair round at `e6ea5789028c` (base `f4579ae07bbf`) fixing the three hosted
CI failures the verify round reproduced locally: `Quality / Contract markers`,
`Quality / Acceptance state` (its chain mandate), and `exact-debt-ledger`
(whose provenance step failed only because the contract-marker ledger did).
Zero test-count delta: markers and a document section only.

## What was broken, and what the fix is

**Contract-marker ledger (2 NEW claims).** `ADR-113026-c5ef` declares
`contracts: [boundary, behavioral]`, and its `tests:` listed two files that
carried no `@pytest.mark.contract` markers — exactly the
`declared-kind-unproven` claims ADR-032's cross-check refuses. The evidence
already existed; it now carries the marker that says so:
`test_cookie_csrf_2315.py` marks the four refusal/passthrough gate tests
`boundary` and the three gate-scoping tests `behavioral`;
`test_auth_selector_2315.py` marks all thirteen selector/identity tests
`behavioral` (the selector's documented behavior axis). The same markers
double as the ADR-082526-ef55 decision evidence below.

**Acceptance-state chain mandate (a taken decision nothing implements).**
The new ADR declared `status: Implemented` with no implementing spec and no
own criteria, so it entered `adrs_without_implementing_spec`, pushed
`completion_claims_unverifiable` over its ceiling (an `Implemented` document
measuring at tier `none`), and pulled `design_coverage` under its floor —
three counters, one cause. Per the gate's own remedy the ADR now carries five
own `**AC-N**` criteria (`## Acceptance criteria` + `ac-modules:` anchored on
`maistro_server.api.auth`, reachable), each ticked and each proven by
`@pytest.mark.ac("ADR-113026-c5ef/AC-N")` on the tests that execute it. The
five criteria measure at the `reachable` rung; the counters returned to their
bounds and the improvement is banked in this branch's own
`quality/ac-state-notes/auto-2315-2315-wire-security-unenforced-controls-onto-the.json`.

**Dispositions truth.** The `security-unenforced-controls` rationale read
"trust_boundary PermissionGrants now gate every sandbox tool op" as if the
ops were on a deployed catalog. They gate every tool op *of the sandbox MCP
server module*, whose only production import today is maistro_server.main's
shutdown cleanup; `mcp_defaults` keeps the filesystem sidecar unseeded
(task #29). The rationale (and group root) now say exactly that, keeping the
row consistent with the round-6 residual note instead of contradicting it.

## Executed evidence at the working tree

- `uv run python scripts/check-contract-markers.py` — rc=0 (was rc=1 with the
  two NEW claims).
- `uv run python scripts/check-ac-state.py --run-tests --ratchet --mandate
  f4579ae07bbf` against a migrated `maistro_test` PostgreSQL — rc=0: ratchet
  OK (counters on ceilings/floor), criterion mandate OK (5 added, all
  proven), chain mandate OK (0 absent links introduced, was 1), decision
  mandate OK.
- `uv run python scripts/check-ratchet-provenance.py` — rc=0 (was rc=1 via
  `check-contract-markers-provenance.py`).
- `uv run python scripts/check-vulture-baseline.py packages/*/src
  --min-confidence 60 --exclude '*/third_party/*'` — rc=0 (1210 reviewed
  identities → 1205 findings); no ledger amendment needed this round.
- `uv run python scripts/check-shipped-surface-truth.py` — rc=0.
- `uv run python scripts/check-reachability.py` — rc=0 (1544 modules, 75
  unreachable); `uv run python scripts/check-reachability-dispositions.py` —
  rc=0 (27 groups).
- `uv run pytest packages/maistro-server/tests/api/test_cookie_csrf_2315.py
  packages/maistro-server/tests/api/test_auth_selector_2315.py -q` — 20
  passed (7 + 13, marker-only edits).

## Residual (unchanged, recorded)

The trust_boundary grant enforcement stays reachable only through the sandbox
MCP server module; no shipped catalog seeds its tools. Wiring or retiring the
sidecar remains a product decision (named root in the dispositions row).
