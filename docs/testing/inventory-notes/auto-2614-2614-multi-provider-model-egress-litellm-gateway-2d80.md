---
inventory-delta:
  packages/hive-conductor/backend/tests: +4
  packages/maistro-core/tests: +29
  packages/maistro-server/tests: +2
  tests/: +15
---
# 2614 multi-provider model egress: fleet pools, per-family provisioning, catalog wiring (+27)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Issue #2614 lands the fleet-egress repair: DB-less LiteLLM fleet pools in
`litellm_config.yaml`, per-family `model.chat` Binding provisioning, and the
shipped `config/providers.yaml` catalog wired through
`provider_config_path`. Every new node ID pins a piece of that against the
shipped files, so the config the containers actually load is what is tested.

**`tests/` +15** — `tests/test_fleet_model_egress_config.py` reads the shipped
YAML the way the loaders do: each fleet pool (zai coding-plan, qwen
token-plan, commandcode) is routed with its own endpoint/key env and no
literal secret; the `"*"` catch-all targets commandcode explicitly; the
litellm compose service renders DB-less (no `DATABASE_URL`, no postgres
dependency) with all six pool vars reaching the container; the catalog loads
with the issue-pinned tier mapping; per-family fallback chains stay within a
family and every chain member resolves; tier selection walks the chain as
models mark unavailable and refuses honestly with the whole fleet down; the
qwen plan allocation parses (45k credits, concurrency cap 3, discount window
22:00–08:00 Asia/Shanghai) with malformed windows rejected at parse time (4
parametrized cases); the shipped `maistro.yaml` points at the catalog and its
dormant fleet bindings pin catalog models with per-pool credential refs.

**`packages/maistro-core/tests` +6** — bootstrap provisioning: declared
`config` carries onto the registered Binding; a pool key registers under its
own ref and a Binding naming it keeps exactly that ref (default key still
registers beside it); an enabled Binding naming an unregistrable pool ref
still fails at startup (#1079 Finding 4); a disabled dormant Binding loads
without its key and its ref becomes registrable once armed (new binding_id —
Bindings are immutable). Plus two container-wiring cases: a malformed
`quota_allocations` section stops `create_container` at boot with the
loader's error, and a well-formed one boots clean.

**`packages/maistro-server/tests` +2** — the catalog seam: a
`provider_config_path`/`provider_gateway_keys` pair declared in
`maistro.yaml` reaches `AgentConfig` (it previously never did, so the router
always composed against an empty registry), and a server started without a
YAML file keeps the empty fail-closed defaults.

**`packages/hive-conductor/backend/tests` +4** — the consumer-side parser for
`MAISTRO_PROVIDER_GATEWAY_KEYS`: compose hands the secret-shaped variable
over optional-and-empty (#367), so hive `Settings` carries the raw string and
`parse_provider_gateway_keys` decodes it — empty parses to no pools, a JSON
object of strings parses to its entries, malformed/non-string JSON refuses at
startup, and `Settings` construction accepts the rendered empty default (a
`dict` field refused it).

## Repair round (same lane, head fa8dd6653 + one commit)

`test_litellm_service_is_db_less_and_config_driven` failed under the root
suite's own invocation (`uv run pytest tests/`): its inline
`from config import parse_provider_gateway_keys` resolved `config` to this
repo's `config/` data directory — a namespace package with no such name —
instead of hive's backend module. Fixed with the path-insertion pattern the
neighbouring `tests/security/test_sentinel_permission_table_armed.py` already
uses; no test added, removed, or renamed, so no delta. Proven in both
single-process orders (root file first / hive suite first) and together with
the sentinel compose-render suite.

## Diff-coverage repair round (same lane, head ee8d3c81a)

The Coverage gate at head fa8dd6653 failed not on a test but on the
diff-coverage floor (`scripts/check-diff-coverage.py`, 90% lines / 80% branch
arcs per changed file): 25.0% of the 12 changed lines in
`maistro/config/loader.py` and 62.1% of the 66 changed lines in
`maistro/providers/config.py`. The arcs the gate named are exactly the ones
coded outside the producer that measures those files. The malformed-
discount-window cases live in the root suite's fleet-egress file and the
`MAISTRO_PROVIDER_GATEWAY_KEYS` happy path is exercised only through
compose-rendered env — neither runs under the maistro-core producer, whose
`--source=packages/maistro-core/src/maistro` is the only data the gate reads
for these files (the #812/#981 shape: the suite that exercises a measured
file must itself be measured).

**`packages/maistro-core/tests` +21** — the same contracts re-homed where
they are measured. `tests/providers/test_config.py` gains the
`quota_allocations` unit tests: the declared qwen-plan spec parses with its
defaults, a spec without a window is valid, a missing section or a
non-mapping root yields no allocation, and every fail-fast branch rejects at
parse time (invalid YAML, section of the wrong type, non-mapping entry,
non-numeric credits_limit, blank provider/plan, non-positive credits_limit,
unknown unit, negative concurrency cap / non-positive period, and the four
malformed-window shapes: wrong format, non-numeric, out-of-range hour,
out-of-range minute, and a window without its timezone).
`tests/config/test_loader.py` gains the `MAISTRO_PROVIDER_GATEWAY_KEYS`
override tests: a JSON object reaches the loaded config, a YAML-declared
entry wins over the env for the same ref id, and the three corrupt shapes
(broken JSON, non-object JSON, non-string values) stop startup with the
loader's ValueError. No production code changed in this round.

## Independent verification round (same lane, head 23054067f)

The round above was re-derived from scratch rather than trusted: all four
coverage producers that touch a file this lane changed were re-run locally
with `quality.yml`'s exact commands and env, then `coverage.xml` was
regenerated and the gate itself re-run.

- `coverage run --branch --source=packages/maistro-core/src/maistro -m pytest
  packages/maistro-core/tests --timeout=30 -q` → 18218 passed, 1385 skipped,
  7 xfailed (exit 0, 9m18s).
- `coverage run --append --branch --source=packages/maistro-server/src/maistro_server
  -m pytest packages/maistro-server/tests --timeout=30 -q` → 776 passed, 18
  skipped (exit 0).
- `coverage run --append --branch --source=packages/hive-conductor/backend
  -m pytest packages/hive-conductor/backend/tests --timeout=30 -q` → 4770
  passed, 120 skipped (exit 0).
- `coverage run --append --branch --source=scripts -m pytest tests/
  tests/test_model_check_consumer_claim.py
  packages/maistro-core/tests/extensions/test_lifecycle_proof.py --timeout=30 -q`
  with `MAISTRO_PROD_PROBE_DOCKER=0 RATCHET_BASE_REV=origin/develop` → 6915
  passed, 144 skipped, 32 subtests passed (exit 0). This is the producer the
  previous round's `tests/test_fleet_model_egress_config.py` ImportError had
  reded; it now runs clean inside the producer that measures it.
- `scripts/check-diff-coverage.py coverage.xml --base origin/develop` → `ok:
  every measured file this change touches is at or above 90% lines / 80%
  branch arcs`. Per file: `providers/config.py` 66/66 changed statements,
  24/24 arcs (was 62.1%); `config/loader.py` 12/12, 4/4 arcs (was 25.0%);
  `config/settings.py`, `container.py`, `types/config.py`,
  `maistro_server/main.py`, hive `config.py` and hive `adapters/maistro_core.py`
  all 100%; `capabilities/model_binding_bootstrap.py` 20/21 statements and
  9/10 arcs — above both floors, with the one uncovered line named below.

The publish-set floor (87%) cannot be moved by this lane: the change adds 107
statements to `packages/maistro-core/src/maistro` at 99.1% coverage, and
adding code covered above the aggregate raises it. The other publish-set
packages (canvas, evolve, rsi, bootstrap) are untouched here.

**`packages/maistro-core/tests` +2** — the one uncovered changed line in the
whole diff was `model_binding_bootstrap.py:152`, the `continue` that skips a
pool entry whose key is blank. That is a reachable production shape, not a
defensive impossibility: `MAISTRO_PROVIDER_GATEWAY_KEYS` is secret-shaped and
compose hands it over optional-and-empty (#367), and the loader validates
string-to-string rather than non-empty, so `{"litellm-gateway:zai": ""}`
arrives whenever a pool is declared before its secret exists. Registering it
would put an empty `api_key` in the scoped credential router — a credential
that authenticates nowhere while reading as configured, and one a
round-robin selection could hand to a live call.

`test_bootstrap_registers_no_credential_for_a_blank_pool_key` pins the skip
structurally (the scope's `key_ids()` holds exactly the default ref and the
configured pool ref), that the configured pool and the default key still
register beside the blank entry, and that a call authorizing only the blank
ref fails closed with `CredentialScopeError` instead of falling through to
the default key it does not name.
`test_bootstrap_loads_an_enabled_binding_naming_a_declared_but_blank_pool_ref`
pins the deliberate asymmetry the module docstring states: an *unknown* ref
is a typo nothing can ever register, so it is refused at startup (#1079
Finding 4), while a *declared-but-unconfigured* ref loads and fails per call.
Without it, a future tightening of `registrable` would silently break the
shipped dormant fleet rows in `config/maistro.yaml`.

Both were shown to fail against the defect they name: deleting the
`if not key: continue` guard makes the `key_ids()` assertion fail with the
blank ref present in the pool. Production code is unchanged in this round.

## JS supply-chain gate repair round (same lane, head bfc0a17ec)

The merge-queue evaluation at this head reds only `JS supply chain (npm audit
+ GuardDog + policy gate)`, on `GHSA-ghv9-86vm-4v8m (critical) cross-spawn`
reported outside the triaged allowlist. This round re-derived the gate verdicts
from fresh evidence instead of trusting that report, and the tree needed no
change.

- Fresh `npm audit --package-lock-only --json` on all three tracked surfaces
  (`packages/hive-conductor/frontend`, `packages/maistro-canvas/frontend`,
  `packages/hive-conductor/tests/e2e`): **zero vulnerabilities each**, exit 0 —
  npm's advisory database no longer reports GHSA-ghv9-86vm-4v8m against this
  tree. Both lockfiles pin `cross-spawn` **7.1.2**, unchanged by this branch (no
  `package-lock.json` in the branch diff), and no waiver may cover the advisory
  anyway: `scripts/npm_audit_gate.py` accepts only no-fix-available triages, so
  a waiver would fail stale immediately (the gate's picomatch precedent, which
  the module docstring records).
- `scripts/js_guarddog_scan.py --output-dir …` re-run over every direct dep at
  its locked version, then `scripts/js_dependency_gate.py` with CI's exact
  `--audit-report`/`--guarddog-report` argument set → `ok: every tracked JS
  surface passes inventory, lock, license, provenance, typosquat,
  install-script, vulnerability, and malicious-package policy` (exit 0).
- `npm audit --json` in `packages/maistro-canvas/frontend` (the ci.yml `test`
  step's shape) → `npm audit OK (0 advisories reported, all triaged in ALLOWED)`
  from `scripts/npm_audit_gate.py` (exit 0). The `Event loop is closed` lines in
  that job's log are the documented pre-existing aiosqlite teardown noise,
  present in develop's passing runs (quality.yml coverage job comment) and
  visible as warnings in every local producer run here too.

The coverage-gate repair claimed by bfc0a17ec was also re-derived rather than
trusted, at this exact head, with `quality.yml`'s commands and env: core
producer 18220 passed / 1385 skipped / 7 xfailed (9m22s), server producer 776
passed / 18 skipped, hive producer 4770 passed / 120 skipped, root producer
(`--source=scripts`, `MAISTRO_PROD_PROBE_DOCKER=0 RATCHET_BASE_REV=origin/develop`)
6915 passed / 144 skipped / 32 subtests; `coverage xml` +
`scripts/check-diff-coverage.py coverage.xml --base origin/develop` → `ok:
every measured file this change touches is at or above 90% lines / 80% branch
arcs` (9 changed files measured, 7 test files exempt by declaration).
`uv run mypy --strict packages/maistro-core/src` → no issues in 863 files;
`ruff check .` / `ruff format --check .` clean; `check-compose-secrets`,
`check-compose-resources`, `check-deployment-claims`, `check-design-model-egress`,
`check-model-egress` (now with a real candidate diff),
`check-foreign-harness-egress`, `check-credential-authority` all exit 0.

One validation-environment note for the next round: installing `guarddog` into
the worktree venv (needed for the JS gate's scanner half) adds `tarsafe`, whose
top-level names are unattributed in `tests/test_dependency_namespaces.py`, and
that gate correctly fails the root producer until `uv sync --locked --extra dev`
restores the locked environment — CI never installs guarddog in the coverage
jobs, so this is a local-only trap, not a branch defect. No suite count moved in
this round, so no `inventory-delta` was recorded.
