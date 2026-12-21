# Epic-20 slice D3 (`epic-20-d3-conductor-stability`, issue #2934) — verification evidence

First-hand verification round for the conductor-stability slice: degraded
modes (#97, #1181), DAG streaming (#1180/#1183/#1184), provider-scoped circuit
breaking (#1203), stream cleanup on unmount (#355), and audit-log pagination
(#358). Role: verifier + writer, lane `L2934`.

The driver produced no `check-*.log` files for either prior attempt (both
ended in provider 429 before any work), so every result below was executed
locally on the lane worktree. No GitHub calls or mutations were made.

## Heads verified

- Assigned head `0857318467` (pre-merge): full battery green (numbers below).
- Assigned base `eebe672ba4` was 15 develop commits ahead of the lane head
  (dependency bumps and the #2966/#3186 M8 dispositions docs). Merged the base
  into the lane per the house develop-sync pattern; no conflicts; merge commit
  `d92047dc58`; `git merge-base --is-ancestor eebe672ba4 HEAD` exits 0.
- Reconciled head `d92047dc58`: battery re-run green, plus ruff, suite
  inventory, and backlog gates.

## Acceptance criteria → executed evidence

### 1. Degraded-mode surface and engine startup atomicity

- `uv run pytest packages/hive-conductor/backend/tests/test_degraded_mode_surface.py -q`
  → **9 passed** (pre-merge) / included in the **186 passed** post-merge run.
- `uv run pytest packages/hive-conductor/backend/tests/test_engine_startup_atomicity.py -q`
  → **23 passed** / included in the same post-merge run.
- `/health`, the UI banner, and `hctl status` agree by construction: `/health`
  renders one `degraded_services` list with per-capability reasons
  (`routes/health.py`, `_degraded_services` / response key at `health.py:464`
  and `health.py:476`); `hctl status` reads that same payload
  (`services/cli_commands.py:108`); the SPA banner fetches `/health` and
  renders each entry's `service` + `reason`
  (`frontend/src/components/DegradedBanner.tsx:20-56`). The tests pin the
  reason text ("no LLM gateway", "episodic decay is not running",
  "redaction inactive"), the kind-only sanitization of raw messages, the
  auditable degraded entry, recovery when the optional service returns, and
  that partial startup fails atomically (rollback/unwind tests, health-visible
  degradation, `/health/ready` gating on in-flight boot and failed starts).

### 2. Circuit-breaker isolation (#1203)

- `uv run pytest packages/maistro-core/tests/test_circuit_breaker.py
  packages/maistro-core/tests/test_circuit_breaker_review_regressions.py -q`
  → **45 passed**.
- Domain-scoping suite: `uv run pytest
  packages/maistro-core/tests/agents/test_circuit_domains.py
  packages/maistro-core/tests/agents/test_conductor.py
  packages/maistro-core/tests/config/test_circuit_max_domains.py -q`
  → **86 passed** (included in the post-merge **131 passed** run).
- The AC's named behaviors are pinned: `test_failing_provider_opens_only_its_own_breaker`
  and `test_successes_are_scoped_to_their_domain`
  (`test_circuit_domains.py:87`, `:101`); shared gateway-level failure is
  representable intentionally via
  `test_gateway_failure_represents_the_shared_dependency` (`:148`) while
  `test_provider_scoped_failure_never_touches_the_gateway_breaker` (`:165`)
  keeps provider failures domain-local. Production scoping is
  `DomainCircuitBank` (`src/maistro/agents/circuit_breaker.py:416-465`): one
  breaker per `(gateway, provider)` failure domain, hierarchical admission,
  bounded cardinality with LRU eviction.

### 3. DAG streaming, cycle/timeout config, unmount cleanup e2e

- `test_chat_streaming.py` + `test_dag_execution_transport_parity.py` →
  **38 passed** (pre-merge).
- `test_graph_runner.py` + `test_dag_run_scope.py` → **63 passed**
  (pre-merge). Live-stream assertions include keepalive frames
  (`test_graph_runner.py:1175`, `:1251`, `:1319`), explicit dropped-event
  announcement with backfill — "dropped live frames must be announced, never
  silent" (`:1337`) — and SSE keepalive honored through client disconnect
  (`test_dag_run_scope.py:269`).
- Full DAG family: `uv run pytest packages/hive-conductor/backend/tests/ -k
  'test_dag' -q` → **360 passed** both pre- and post-merge.
- #1184 effectiveness is pinned by
  `test_canonical_dag_runner.py`: `test_cycle_is_rejected_before_execution`
  (`:207`), `test_declared_max_cycles_is_enforced_and_reported` (`:669`),
  `test_declared_node_timeout_becomes_the_canonical_attempt_deadline`
  (`:749`), `test_changing_the_declared_node_timeout_changes_whether_work_survives`
  (`:788`), plus out-of-policy clamp/refusal tests (`:817`, `:836`).
- Unmount-cleanup e2e on this tree, in the CI harness (`docker compose -f
  docker-compose.test.yml --profile test up -d hive`, then the `e2e-tests`
  service running `npx playwright test --config=tests/e2e/playwright.config.ts
  dag-builder-unmount-cleanup`): **4 passed** against the built SPA served by
  the real backend container — run at the pre-merge tree and re-run after
  rebuilding both images at the reconciled head. The spec proves the
  pre-ack close defers to the `started` safe point, post-ack unmount closes
  the socket and nulls handlers, nothing is sent over the wire on the way out,
  no page errors, and a remount opens exactly one new socket.

### 4. Audit-log pagination

- `uv run pytest packages/hive-conductor/backend/tests/test_audit_pagination.py
  packages/hive-conductor/backend/tests/test_audit_convergence.py -q` →
  **53 passed**. Growth bounds are real assertions, not fixtures:
  `test_limit_clamped_to_the_maximum_page_size` (`:155`),
  `test_no_request_gets_more_than_the_maximum_page_size` (`:163`),
  `test_export_is_capped_and_streamable` (`:455`), cursor stability,
  scope isolation, and durable/memory parity are all pinned.

No residuals requiring a Slice-5 deferral were found in this round.

## Gates at the reconciled head `d92047dc58`

- `uv run ruff check .` → "All checks passed!" (one pre-existing invalid
  `# noqa` warning on
  `packages/maistro-core/src/maistro/graph/nodes/discovery_source_fetch.py:67`,
  untouched by this lane).
- `uv run ruff format --check .` → 5070 files already formatted.
- `uv run python scripts/check-suite-inventory.py` → 21 suites match.
- `uv run python scripts/check-backlog-consistency.py` → OK (167 items).

## Known invocation-composition artifact (pre-existing, not a defect)

Running `packages/maistro-core/tests/config/test_circuit_max_domains.py` and
hive-conductor backend tests in the **same** pytest invocation errors at
fixture setup with `ImportError: cannot import name
'parse_provider_gateway_keys' from 'config'
(packages/maistro-core/tests/config/__init__.py)`: pytest's prepend
import-mode puts `packages/maistro-core/tests` (no `__init__.py` at that
level) on `sys.path`, so its `config/` helper package shadows the backend's
flat `config.py`. The lane's merge touched none of these paths; suites are
run per package by CI and by the documented workflow, and all per-package
runs above are green. Left as-is; a potential rename of the core test helper
package is upstream hygiene, not slice acceptance.
