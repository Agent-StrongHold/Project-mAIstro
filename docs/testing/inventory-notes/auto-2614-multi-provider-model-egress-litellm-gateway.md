# Independent validation round — #2614 multi-provider model egress (lane L2614)

Assigned head `f4579ae07bbff3c66c7cd31d3476849a1a16fb67`, develop base
`f4579ae07bbff3c66c7cd31d3476849a1a16fb67` (merge base == base; the branch sits
exactly on develop). Worktree was clean at start and at end of this round; no
production code, no test, no ledger, and no gate configuration was changed. No
GitHub mutations were performed.

Issue #2614 (`[P1] Multi-provider model egress: litellm gateway fleet-pools +
capability_bindings provisioning + provider registry wiring`) was open at the
captured snapshot (2026-12-01T03:51:18Z, 0 comments, no linked PRs, no markers).
This round re-derived, from the assigned head itself, which of the issue's five
acceptance criteria are actually satisfied — none were inherited from an earlier
verification claim.

## Evidence re-derived at the assigned head (no earlier claim trusted)

1. **Repo compose/litellm config carries the fleet pools (deploy-survivable).**
   NOT satisfied. `litellm_config.yaml` (`model_list:` at line 7) ships generic
   provider entries only (`gemini/gemini-2.5-flash` … `openrouter/openai/gpt-4o-mini`,
   last at line 63) plus a bare catch-all `model_name: "*"` at line 68 whose
   `litellm_params.model` is also `"*"`. The fleet pools named in the issue body
   — zai coding-plan (`glm-5.4`/`glm-5.3-flash`/`glm-5.3-flashx`),
   qwen-token-plan (`qwen4-max`/`qwen3.8-max`/`qwen3.8-flash`), commandcode
   wildcard — are absent, so the durable "promote the staging compose/model_list
   changes to the repo" fix has not landed. The compose service also still wires
   the DB-backed mode (`docker-compose.yml` line 241 `DATABASE_URL=postgresql://…@postgres:5432/litellm`,
   `depends_on: postgres` at line 263), where the issue's durable fix is the
   DB-less config-driven routing path.

2. **Provisioned bindings carry provider + config per family; credential_refs
   name per-provider credentials.** NOT satisfied. The canonical
   `Binding` defaults `provider_name: ""` (`packages/maistro-core/src/maestro/capabilities/binding.py:57`,
   "an empty value means normal provider selection/fallback policy applies") and
   `config` defaults to `{}`; the operator-declared `ModelBindingConfig`
   (`packages/maestro-core/src/maestro/types/config.py:160`) likewise defaults
   `provider_name: ""` (line 175). The bootstrap
   (`packages/maestro-core/src/maestro/capabilities/model_binding_bootstrap.py:75-86`)
   registers exactly one gateway-scoped credential under
   `DEFAULT_MODEL_GATEWAY_CREDENTIAL_REF = "litellm-gateway"`
   (`packages/maistro-core/src/maestro/capabilities/providers/llm_gateway.py:56`)
   from `AgentConfig.litellm_key`, and refuses any other `credential_refs`
   entry, so no per-family/per-provider credential reference exists to name.

3. **`provider_config_path` set; registry catalog loads; router picks by tier with
   fallback chains.** PARTIAL / not satisfied at repo scope. The wiring seam exists
   (`packages/maestro-core/src/maistro/container.py:3216-3217` loads
   `maistro.providers.config.load_provider_registry(config.provider_config_path)`
   when set, else an empty `InMemoryProviderRegistry`; `packages/hive-conductor/backend/config.py:254`
   defaults `provider_config_path: str = ""`). The cost-aware router
   (`packages/maestro-core/src/maestro/providers/router.py`) does carry tier/budget
   selection and `fallback_to` chains, and the adapter SDK
   (`packages/maistro-core/src/maestro/capabilities/provider_adapters.py`) registers
   adapter models into that same registry. What is absent is the shipped
   `config/providers.yaml` catalog itself (no `providers.y*ml` file exists anywhere
   in the tree) and the compose/Settings wiring that points a deployment at it.

4. **Quota allocations populated from provider pricing + qwen-plan rates; evidence
   rows recorded per invocation.** PARTIAL. The quota machinery is present and
   exercised: `invocation_quota_allocations` (sqlite + pg + durable contract tests
   under `packages/maistro-core/tests/quota/`), provider usage recorded from the
   resolved binding (`packages/maestro-core/src/maestro/quota/pg_invocation_quota.py:150,186`,
   `sqlite_invocation_quota.py:338`). The qwen-plan allocation values
   (45k credits, concurrency cap 3, discount window 22:00-08:00 Asia/Shanghai) and the
   `providers.json` pricing source are not present as repo-shipped configuration in
   this tree.

5. **Even-burn verified: 7-day per-pool usage spread across zai/qwen-plan/commandcode
   proportional to allocation, no pool pinned while others idle.** UNVERIFIABLE in this
   environment. The deterministic fleet-routing bench
   (`scripts/bench_fleet_routing.py`, `tests/test_bench_fleet_routing.py`,
   `docs/benchmarks/fleet-routing-baseline.json`) covers the offline selection
   policy; the live 7-day spread measurement requires the deployed staging stack.

## Executed validation this round (assigned head, clean tree)

| Command / scope | Outcome |
|---|---|
| `uv run ruff check .` | pass (All checks passed!) |
| `uv run ruff format --check .` | pass (7535 files already formatted) |
| `uv run python scripts/check-design-model-egress.py` | pass (38 modules / 4 pages) |
| `uv run python scripts/check-compose-secrets.py` | pass (9 Compose files, no credential handed out) |
| `uv run python scripts/check-compose-resources.py` | pass (8 profiles bounded) |
| `uv run python scripts/check-deployment-claims.py` | pass |
| `uv run python scripts/check-foreign-harness-egress.py` | pass |
| `uv run python scripts/check-credential-authority.py` | pass |
| `uv run python scripts/check-model-egress.py` (no candidate diff) | FAIL by design — base revision resolves to HEAD itself; comparison cannot fail on a clean tree |
| `uv run pytest tests/test_llm_gateway_compose.py tests/test_check_design_model_egress.py tests/test_check_model_egress.py tests/test_check_foreign_harness_egress.py packages/maestro-core/tests/providers packages/maestro-core/tests/capabilities/test_model_binding_bootstrap.py packages/maestro-core/tests/capabilities/test_model_chat_egress.py packages/maestro-core/tests/capabilities/test_invocation_store.py -q` | 204 passed, 1 failed — the single failure is the clean-base degenerate case above, not an egress defect |
| `uv run pytest tests/test_prod_stack_boot_contract.py tests/test_check_compose_secrets.py tests/test_get_sh_recovery.py packages/maistro-core/tests/quota -q` | 318 passed, 31 skipped |

No driver-supplied `check-*.log` files existed in the assigned job directory at the
start of this round (only `dispatch-context-receipt.json`, `dispatch-context.json`,
`events.jsonl`, `manifest.json`, `prompt.txt`, `state.json` were present); the
deterministic gates above were re-executed locally instead.

## Conclusion

The acceptance criteria are not met at the assigned head and no earlier claim was
relied upon. The repair is well-bounded (fleet pools into `litellm_config.yaml`,
DB-less gateway wiring, per-family Binding provisioning, shipped
`config/providers.yaml` + `provider_config_path`, quota allocation wiring, live
even-burn evidence) but none of it has landed on this branch yet.

No suite count moved in this round, so no `inventory-delta` was recorded.
