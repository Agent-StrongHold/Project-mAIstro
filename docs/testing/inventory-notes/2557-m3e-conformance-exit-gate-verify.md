---
inventory-delta:
  tests/: +0
---

# verify-2557-m3e-conformance-exit-b90fe781c

Verification record for lane L2557 (issue #2557 "Gate Project-first Workspace
architecture and production experience conformance", implement round, job
`92988bba1acb4894bd358c4947e55ce4`) at head `b90fe781c04008b91879d4315fb540f45b14f49b`
(develop base `3caeb79dd9c7c7001751ec33515d1d54d3c47469`, tree clean, one lane
commit: the M3-E conformance exit gate). The job directory carried no driver
`check-*.log` files, so every check below was executed by this round at the
exact head. This note moves no test counts.

## Verifier-executed checks (all at b90fe781c0)

- `uv run pytest tests/test_check_m3e_conformance_exit.py -q` — **22 passed**
  (0.77s), matching the recorded `tests/: +22` delta.
- `uv run ruff check .` — **All checks passed** (repo-wide, CI parity).
- `uv run ruff format --check .` — **7665 files already formatted**.
- `uv run python scripts/check-suite-inventory.py` — every collectable suite
  `ok`, including `tests/: 7149`; the 6 failing collections
  (`extensions/reference-greeter`, `extensions/reference-gallery/*`,
  `packages/maistro-ext-harness`) are `ModuleNotFoundError` gaps of this WSL
  venv and reproduce identically at base `3caeb79dd` (checked in a throwaway
  detached worktree) — pre-existing environment state, not lane drift.
- `uv run python scripts/check-doc-links.py` — **exit 0**, 0 broken relative
  links.
- `uv run python scripts/check-workspace-retirement.py` — **OK**: 89 ledger
  entries match the tree, tolerated importers 78→78 vs base (ratchet intact).

## Live gate behavior (scripts/check-m3e-conformance-exit.py)

- Honest ledger (`exit_ready: false`, the committed
  `quality/m3e-conformance-evidence.json`) — **exit 0**, prints each unmet
  criterion mapped to its owning issue (#2553 nav, #2558 owner HTML,
  #1048 journeys, #2554 conformance, #2551 migration inventory, #2549 UAT).
- Negative control 1 — false closure claim against the real tree: **exit 1**,
  7 findings (every required acceptance claim missing).
- Negative control 2 — complete-shaped claim whose UAT record is
  `evidence_class: "mock-only"`: **exit 1**, `closure on 'mock-only' evidence
  is forbidden by #2557` (forbiddance verbatim).
- Negative control 3 — full-shaped claim asserting the nav gate while the real
  `AppShell.tsx` still carries the legacy rail: **exit 1**, 19 nav findings
  re-derived from the tree (`no Projects entry`, 18 `legacy subsystem
  destination ... reintroduction rejected`) — the gate refuses to take the
  ledger's word over the tree.

## Acceptance sweep (issue checklist → evidence at this head)

| Criterion | Disposition | Evidence |
|---|-------------|----------|
| Nav gated to Home/Projects + approved utilities | UNMET (owned by #2553 on #2551 contract) | `AppShell.tsx` still carries 20 legacy destinations, no `/projects`; gate control 3 rejects closure over it |
| Versioned owner HTML + deterministic fixture + visual matrix | UNMET (owner HTML on DRAFT PR #2558) | `docs/product/reference/` absent at this head; `waiting_on` maps the AC to #2558 |
| Production browser journeys | UNMET (owned by #1048/#2554/#2555/#2556) | `packages/hive-conductor/frontend/e2e/` holds 9 legacy-surface specs only |
| Same-resource/revision/pin/isolation conformance | UNMET (owned by #2552/#2554) | `grep module_registry\|ModuleRegistry\|CompositionRuntime` over hive-conductor = 0 matches |
| Forbid closure on mock-only / skipped / unavailable / token-only / isolated evidence | **MET by the lane commit** | forbidden classes rejected verbatim (controls 1–3 above); 22 tests cover each class and the degenerate claim paths |
| Inventory completeness + linked commits/AC/test paths + preserved M1/M2 gates | Gate instrument MET; inventory *content* owned by #2551/#2552/#2274 | `migration-inventory` claim requires inventory doc, full-SHA linked commits, ac_links, existing preserved gates |
| DoD: browser tests + negative controls in CI, integrated UAT | UNMET by design of the dependency chain | gate deliberately not wired into CI yet (documented in script docstring + prior note); wiring lands with the sibling chain |

## Disposition

The lane commit (`b90fe781c`) delivers the enforcement instrument that is
#2557's own gate concern; every remaining criterion waits on the open sibling
chain per the issue's own dependency line ("Depends on: #2551 for contract;
final exit requires #1048, #2549, #2274 and all composition implementation
siblings (#2552–#2556)") and its DoD note ("contract can land early but issue
remains open until real exit proof"). No repairable defect was found in the
lane's deliverable: all executed checks pass, and the gate demonstrably rejects
false closure on the real tree.
