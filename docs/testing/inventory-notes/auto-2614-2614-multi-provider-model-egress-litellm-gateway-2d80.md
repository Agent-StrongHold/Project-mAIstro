---
inventory-delta:
  packages/hive-conductor/backend/tests: +4
  packages/maistro-core/tests: +27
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
