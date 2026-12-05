---
inventory-delta:
  packages/maistro-core/tests: 0
  packages/maistro-server/tests: 0
  packages/hive-conductor/backend/tests: 0
---

# #2315 — round 16: full verification recert at head `c999de84358e`

No test added, no production edit, zero suite delta. This round re-executed the
entire deterministic battery itself (the driver produced no `check-*.log` files
for this job) and closes the verifier's one UNVERIFIED gate. Findings from the
previous verify round (`NEEDS-REPAIR`) are re-adjudicated below against
reachable behavior at this exact head.

## Deterministic battery, executed at this head

- `uv run ruff check .` → exit 0. `uv run ruff format --check .` → exit 0
  (7684 files formatted).
- Lane pytest: core security/sandbox/server-API battery (12 files) →
  **273 passed**; hive engine/atomicity/task-policy battery → **79 passed**.
- `scripts/check-suite-inventory.py` per suite → exit 0 ×3: hive 4939,
  maistro-core 19926, maistro-server 838 (0 duplicate/redundant files).
- `scripts/check-reachability.py` → exit 0 (1562 production modules, 75
  unreachable). `scripts/check-reachability-dispositions.py` → exit 0 (28
  groups: 29 CONNECT, 20 LIBRARY, 26 RETIRE). `check-convergence-matrix.py` →
  exit 0 (52 subsystems).
- `scripts/check-vulture-baseline.py packages/*/src --min-confidence 60
  --exclude '*/third_party/*'` (CI's exact arguments) → exit 0, base
  `3caeb79dd9c7` vs candidate `c999de84358e`: 1208 reviewed → 1201 findings,
  all banked.

## Acceptance-state gate: measured, rc=0 (was the verifier's UNVERIFIED row)

Scratch `pgvector/pgvector:pg18` container on :18543, `uv run alembic upgrade
head` (075), then `scripts/check-ac-state.py --run-tests --ratchet --mandate
3caeb79dd9c7c7001751ec33515d1d54d3c47469` → **exit 0**: design coverage
**45.4467%** sits exactly on the banked floor, all 10 debt counters on their
ceilings, mandate OK (0 decisions materially touched, 0 unproven).

Environment pitfall that produced a false undercount on the first attempt (kept
here so no future verifier re-derives it): `MAISTRO_TEST_PG_DSN` is consumed
directly by `asyncpg` (`tests/conftest.py:384`, `tests/persistence/conftest.py:82`,
personas/scheduling/workspaces suites) and therefore must be the **plain**
`postgresql://` form — the persistence conftest upgrades it to
`postgresql+asyncpg://` itself (`conftest.py:108`). Passing the SQLAlchemy
dialect form makes ~357 fixture setups error and undercounts design coverage to
41.2268 with 88 specs at zero — numerically close to the no-PG shape (40.7978,
88 at zero) — before any conclusion about the tree. `MAISTRO_TEST_DATABASE_URL`
(plain form) must also be set for the canonical-events migration fixture. With
both set, the maistro-core ac-marked run is 1429 passed / 1 skipped / 0 errors
and the gate is green. Scratch container removed after the run.

## trust_boundary residual, re-adjudicated at this head

The previous verify round's remaining substantive finding stands, and this
round's fresh evidence narrows it to what it actually is:

- The grant mechanism is real and fail-closed where wired
  (`tools/sandbox/server.py`: every data op grant-checked; production mint via
  `create_grant_for_task`; pinned by tests that fail against the pre-round-15
  mint).
- Its only host is unreachable from every shipped path. Fresh grep at this
  head: **no FastMCP mount exists anywhere** in `maistro-server` or
  `hive-conductor` — the sole src importer of `tools/sandbox.server` is
  `maistro_server/main.py` shutdown cleanup; `mcp_defaults.platform_mcp_catalog`
  seeds only Atlassian Rovo (filesystem-local unseeded per #29's recorded UX
  rationale). The other execution family is equally unreachable:
  `capabilities_wiring.py` registers no `harness_runner` provider, so the
  microvm-exec providers (pi/openclaw/opencode/codex) that bypass grants
  degrade to SAFE_NOOP (`routes/harness.py` 503), i.e. they do not run at all.
- Issue acceptance therefore reads on trust_boundary: "invoked on the Workspace
  Agent chat/tool path … or retiring them" — it is neither, and no comment
  among the issue's 102 supplies the owner ruling the round-14 note demanded.

Neither remaining repair is in worker scope: seeding the sidecar into the
catalog without a deployed sidecar recreates exactly the permanently-
disconnected UX that #29 removed, and shipping the sidecar is deployment
infrastructure the dispositions row forbids inventing ("Do not invent Conduit
mounts"); unilaterally moving a named security control to RETIRE contradicts
`mcp_defaults`' documented opt-in future and is an owner decision. Recorded
here as the residual; requires the #29 owner ruling (seed+deploy → then
CONNECT, or RETIRE). No ledger row was edited this round (no gate failure;
ledger edits outside an exact-debt-ledger CI-repair round are out of scope).

## Non-code residuals (unchanged, both outside worker authority)

- PR #2590 body is still the claim-stake draft and trips the #2646 admission
  gate; GitHub mutations are prohibited for this lane.
- Hosted CI legs at this head: not observable without a push (none performed).

## Acceptance scorecard at `c999de84358e`

- guardrail / strike_recovery / task_policy / flag_response-RETIRE: met
  (273-test battery + park test green this round).
- auth backends wired; demo/static retired: met (selector/cookie-csrf tests in
  the battery; RETIRE row pinned by the park test).
- dispositions pruned; reachability gates green: met (all three gates exit 0
  above).
- #1202 coordination, no duplicate scanners: met (single grant factory; no
  scanner module added).
- trust_boundary product entry point: **unmet — owner decision (#29)**, per
  the re-adjudication above; every other criterion is proven at this head.
- ac-state ratchet with tests: **met** (exit 0, on the banked floor).
