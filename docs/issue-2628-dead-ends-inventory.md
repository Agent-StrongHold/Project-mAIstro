# Issue #2628 — production dead-end stub inventory, verified resolution

Verified 2026-12-02 against head `091f4604e1e2a27b5303b65f5ca4fe4c679a241d`
(production `src` trees; tests/protocols/abstracts treated per the issue's own
convention: a Protocol or abstract base **with real implementations or
overrides** is not a dead end). Resolution classes:

- **IMPLEMENTED-ELSEWHERE** — the claim's "no implementations anywhere" is
  false; real implementations/overrides exist and are wired.
- **DORMANT-MARKED** — genuinely unimplemented, but carries an explicit,
  truthful marker naming the governing spec/ruling and is unreachable from
  production paths (the #54 honest-dormancy pattern; acceptance option 2).
- **MARKER-CORRECTED** — was unimplemented *and* mislabelled; this round
  corrected the record.

| # | Issue claim | Verdict | Evidence |
|---|-------------|---------|----------|
| 1 | `orchestrator/waves/ensemble.py:238 compare` — NotImplementedError, no override | DORMANT-MARKED | `LLMJudgeComparator.compare` (`packages/maistro-core/src/maistro/orchestrator/waves/ensemble.py:231-239`) raises a truthful Phase-2 message citing SPEC-070226-b624 (`docs/specs/SPEC-070226-b624-orchestrator-waves.md`). It is constructed by no production code: the ensemble default comparator is `QualityComparator` (`ensemble.py:323`). Pinned by `packages/maistro-core/tests/orchestrator/waves/test_ensemble.py:138`. Per-issue spin-off #2652 re-verified at `22a01826727e` and closed as this same deferral — see `docs/issue-2652-ensemble-compare-disposition.md`. |
| 2 | `hive-conductor/backend/services/registration_policy.py:107-113 durable/read/write` — no implementations | IMPLEMENTED-ELSEWHERE | Lines 107-120 are the `RegistrationRecordStore` **Protocol**. Real implementations: `EphemeralRegistrationRecordStore` (`registration_policy.py:122-143`) and `PersistedRegistrationRecordStore` (`:141-165`, acknowledged writes over `PersistedStore` per #1179/#1238). Production wires the persisted store at startup: `packages/hive-conductor/backend/services/foundation.py:195-198`. Pinned by `packages/hive-conductor/backend/tests/test_registration_policy.py`. |
| 3 | `maistro-canvas/canvas/publishing.py:491 execute_export` — docstring-only | MARKER-CORRECTED | `ExportRunSpine` is a Protocol with **no** `RunExecutionService` adapter anywhere (repo-wide grep: only canvas defs + test `FakeSpine`). The reachable production path never calls an unimplemented method: `GovernedCanvasExporter.export_canvas` takes the `run_spine=None` branch (`publishing.py:612-628`) — deterministic request-scoped `canvas-export:` ids plus the governed Invocation with effect-key idempotency. The docstring previously claimed "Implemented (in production wiring) by an adapter over `RunExecutionService`", which was false; corrected this round to an explicit dormancy disposition (#2628). Shipped fallback pinned by `packages/maistro-canvas/tests/test_publishing.py:328`; the spine path by `:556`. |
| 4 | `maestro-canvas/canvas/executor.py:62/67/70 scan_prompt, is_registered, get_default_draft` — NotImplementedError, no overrides | IMPLEMENTED-ELSEWHERE | `_WardenProtocol`/`_ModelRegistryProtocol` (`executor.py:69-79`) are never instantiated; they exist only as annotations for injected dependencies (`executor.py:200-201`). Real implementations: `packages/maistro-server/src/maistro_server/canvas_runtime.py:333-336` (`is_registered`/`get_default_draft`) and `:360` (`scan_prompt`); canvas-side Protocols at `composition.py:61-69`. Pinned by `packages/maistro-canvas/tests/test_executor.py`. **#2647 follow-up:** the contracts were re-declared as `@runtime_checkable` Protocols with `...` bodies — the same convention category this sweep already excluded — so a future AST pass cannot re-flag them; production conformance is pinned by `TestDependencyContracts` (canvas) and `TestExecutorDependencyContracts` (server), and the `cast(Any, ...)` at the composition seam is gone (mypy checks it structurally now). |
| 5 | `maistro-core/extensions/service.py:168 load` — no override | DORMANT-MARKED | `UnwiredExtensionLoader.load` (`service.py:165-172`) is the deliberate fail-closed default: installing moves the record to `FAILED` and raises a truthful "no activation loader is wired" error — a crash at the activation step, never a silent no-op or improvised import. Default wiring pinned by `packages/maistro-core/tests/extensions/test_container_wiring.py:60`. |
| 6 | `portability/agents.py:56/58 detect, to_agent_card` — no overrides | IMPLEMENTED-ELSEWHERE | `AgentImporter` is a Protocol (`agents.py:53-59`) with real implementations: `OpenAIAssistantImporter` (`agents.py:95`), `ClaudeCodeAgentImporter` (`agents.py:115`), `PiAgentImporter` (`maistro/agents/importers/pi.py:52`); the registry defaults to the first two (`agents.py:152`). Pinned by `packages/maistro-core/tests/portability/test_portability.py`. |
| 7 | `portability/skills.py:35 detect` — no overrides | IMPLEMENTED-ELSEWHERE | `SkillImporter` Protocol (`skills.py:32-37`) implemented by `ClaudeCodeSkillImporter` (`skills.py:40`) and `MCPManifestImporter` (`skills.py:57`); `SkillImporterRegistry` defaults to both (`skills.py:91`). Pinned by `packages/maistro-core/tests/portability/test_portability.py`. |
| 8 | `maistro-evolve/benchmarks/osworld.py:11 run_osworld` | DORMANT-MARKED | `run_osworld` (`osworld.py:11-40`) raises with a truthful rationale (no desktop-VM/display/GUI-automation substrate) citing SPEC-202 §3 (`docs/specs/SPEC-202-evolve-fitness-fidelity.md`). Deliberately **not** registered in `PROXY_BENCHMARKS` (`benchmarks/__init__.py:29-32`), removed from fitness weights (`fitness.py:16`), documented in `types.py:56-61`. Pinned by `packages/maistro-evolve/tests/benchmarks/test_osworld.py`. |
| 9 | `benchmarks/third_party/ifeval/instructions.py:113-122` | IMPLEMENTED-ELSEWHERE | Lines 113-122 are the vendored `Instruction` **abstract base**; every concrete checker overrides all four methods (`ResponseLanguageChecker`:126, `NumberOfSentences`:180, `PlaceholderChecker`:248, `BulletListChecker`:293, `ConstrainedResponseChecker`:342, …). Standard template-method base, not a dead end. Pinned by `packages/maistro-evolve/tests/benchmarks/test_ifeval.py`. |
| 10 | `maistro-design/version_store.py:196-202 append_version/get_version/versions` — ellipsis stubs | IMPLEMENTED-ELSEWHERE | Lines 191-215 are the `ArtifactVersionStore` **Protocol** ("Persistence boundary for versioned creative artifact state"). `PgArtifactVersionStore` (`version_store.py:250`, "PostgreSQL (and SQLite-compatible) `ArtifactVersionStore`") implements it. Pinned by `packages/maistro-design/tests/test_artifact_versions.py`. |
| 11 | `maistro-rsi/benchmarks/swebench_pro.py:99 load_remote_samples` | DORMANT-MARKED (M5, inventory-only) | `load_remote_samples` (`swebench_pro.py:99-113`) raises with a truthful rationale (real dataset needs network + per-task repo checkouts; embedded samples are the offline path). Only caller is its pinning test `packages/maistro-rsi/tests/test_swebench_pro.py:89-91`. M5-deferred per the #54 ruling; the issue itself lists it inventory-only. |
| 12 | `maistro-rsi/sandbox/microvm.py:126 restore`, `sandbox/local.py:152 restore` | DORMANT-MARKED (M5, inventory-only) | Both `restore` implementations raise `KeyError` on unknown ids and `NotImplementedError` with truthful guidance ("rebuild the sandbox from the labeled git ref instead"). No `.restore(` call sites exist in `maistro-rsi` production code. Recovery path dormant per the #54 ruling. |
| 13 | `graph/nodes/base.py:273 _execute` — abstract, zero overrides | IMPLEMENTED-ELSEWHERE | `_execute` (`packages/maistro-core/src/maistro/graph/nodes/base.py:273-275`) is the template-method hook invoked at `graph/run.py:230`; **24** node modules under `graph/nodes/` override it (e.g. `transform_alias_keys.py:66`, `infra_approval_action.py:225`, `airtable_poll.py:72`, `human_ask_question.py:80`, `agent_spawn_harness.py:755`, `human_fence.py:92`, `discovery_scout.py:185`, `rsi_quota_pace_trigger.py:129`). "Zero overrides" is factually wrong; concrete node execution paths do not bypass it — they *are* it. |

## Acceptance mapping

The issue's acceptance — "each item above either gets an implementation, an
explicit owner-ruled dormancy marker (#54 pattern), or removal with its
issue" — is satisfied as follows:

- **Implementation already exists**: items 2, 4, 6, 7, 9, 10, 13 (the issue's
  scan conflated Protocol/abstract-base convention stubs with dead ends —
  exactly the category its own "verified non-dead-ends" note excludes).
- **Explicit dormancy marker**: items 1, 5, 8, 11, 12 already carry truthful
  markers naming the governing SPEC/ruling, and none is reachable from a
  production default path.
- **Item 3** was the one real gap: an unimplemented Protocol whose docstring
  claimed a production adapter exists. Corrected in
  `packages/maistro-canvas/src/maistro_canvas/canvas/publishing.py` to an
  explicit disposition (no adapter wired; shipped path is the documented
  request-scoped fallback; wiring the adapter is the remaining work). No
  implementation was invented this round and nothing was removed — both would
  exceed an inventory-round mandate (an adapter belongs to the canvas run-spine
  follow-up; removal would discard a test-pinned designed seam).

No code path's behavior changed: the only production-tree edit is docstring
text on `ExportRunSpine`.
