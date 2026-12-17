---
id: SPEC-121526-2cb5
title: "Builders named-ops spine, model packs, Pack Refinery, and strict shell permissions"
repo: maistro-engine
kind: spec
status: Tests Passing
created: 2026-12-15
accepted: 2026-12-15
history:
  - status: Proposed
    date: 2026-12-15
  - status: Accepted
    date: 2026-12-15
  - status: AC Defined
    date: 2026-12-15
  - status: Tests Passing
    date: 2026-12-15
substrate:
  - maistro-engine#ADR-090
  - maistro-engine#ADR-121526-610a
  - maistro-engine#ADR-100126-a9c4
  - maistro-engine#ADR-072726-0d6b
implements:
  - maistro-engine#ADR-121526-610a
related:
  - maistro-engine#ADR-099
  - maistro-engine#SPEC-200
  - maistro-engine#SPEC-201
  - maistro-engine#SPEC-278
  - maistro-engine#ADR-088
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-core/tests/builders/test_named_ops_turn.py
  - packages/maistro-core/tests/builders/test_model_pack_schema.py
  - packages/maistro-core/tests/builders/test_compound_bash.py
  - packages/maistro-core/tests/builders/test_compound_bash_properties.py
  - packages/maistro-core/tests/builders/test_hunk_approval.py
  - packages/maistro-core/tests/builders/test_pack_refinery.py
  - packages/maistro-core/tests/builders/interactive/test_inferred_pack_dispatch.py
  - packages/maistro-core/tests/builders/test_bash_guard_sandbox.py
  - packages/maistro-core/tests/builders/test_interactive_execution.py
  - packages/maistro-core/tests/builders/test_spec121526_coverage.py
ac-modules:
  AC-1: maistro.builders.named_ops
  AC-2: maistro.builders.named_ops
  AC-3: maistro.builders.named_ops
  AC-4: maistro.builders.packs.policy
  AC-5: maistro.builders.packs.compile
  AC-6: maistro.builders.packs.schema
  AC-7: maistro.security.sentinel.bash_split
  AC-8: maistro.security.sentinel.bash_split
  AC-9: maistro.builders.lane_permissions
  AC-10: maistro.builders.hunk_apply
  AC-11: maistro.builders.packs.refinery
  AC-12: maistro.builders.packs.registry
layer: Ability
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-121526-2cb5: Builders named-ops spine, model packs, Pack Refinery, and strict shell permissions

## Context

[ADR-121526-610a](../adr/ADR-121526-610a-builders-harness-architecture.md) commits Builders to
three pillars across v1.0 (M1/M3) and v1.1 (M2). This spec defines interfaces, delivery slices,
and falsifiable acceptance criteria. SPEC-200 remains authoritative for execution contexts and
ephemeral worktrees; this spec extends shell grammar and pack artifacts without replacing
Quartermaster or the DAG executor.

## Goals

1. Canonical, durable Builders turns on `RunStore` / `InvocationStore` with named ops and strict tool JSON.
2. Declarative, content-addressed Model Packs with inferred-model trust caps and v1.1 Refinery → governance promotion.
3. v1.1 Sentinel + SandboxedShell compound-bash evaluation, child permission intersection, and per-hunk patch approval.

## Non-goals

- Hosting Builders turn loops, sandbox executors, or pack policy in **`maistro-bootstrap`**
  (installer-only per [SPEC-180](SPEC-180-maistro-install-bootstrap.md) and
  [ADR-121526-610a](../adr/ADR-121526-610a-builders-harness-architecture.md)).
- macOS Seatbelt profiles as the default Linux/server sandbox.
- Dedicated Evolution UI (v1.2); v1.1 uses Attention / builders confirm flows only.
- Replacing ADR-099 graph executor or removing `BuildersOrchestrator` stage records.
- Auto-promoting pack or genome changes without human approval and recorded evaluation evidence.

## Decision

### 1. Named-ops inventory and canonical mapping (v1.0, M1/M3)

**Module home (target):** `packages/maistro-core/src/maistro/builders/named_ops.py`

```python
from enum import StrEnum
from typing import Any


class NamedOp(StrEnum):
    TURN_START = "turn.start"
    USER_INTAKE = "user.intake"
    PACK_RESOLVE = "pack.resolve"
    CONTEXT_COMPACT = "context.compact"
    PROMPT_ASSEMBLE = "prompt.assemble"
    REQUEST_ASSEMBLE = "request.assemble"
    AUTH_ENSURE = "auth.ensure"
    REQUEST_SEND = "request.send"
    STREAM_CONSUME = "stream.consume"
    TOOLCALL_DECODE = "toolcall.decode"
    PERMISSION_CHECK = "permission.check"
    PERMISSION_ASK = "permission.ask"
    TOOL_INTENT_LOG = "tool.intent.log"
    TOOL_EXECUTE = "tool.execute"
    RESULT_SERIALIZE = "result.serialize"
    ERROR_REQUERY = "error.requery"
    SPEND_RECORD = "spend.record"
    TURN_END = "turn.end"


MAX_STEPS_PER_TURN: int = 50
IDENTICAL_CALL_LIMIT: int = 3
```

**`OpEvent`** — frozen dataclass or typed dict persisted on the active `Attempt`:

| Field | Type | Notes |
|-------|------|-------|
| `op` | `NamedOp` | Required |
| `step` | `int` | Monotonic within turn |
| `attempt_id` | `str` | Canonical Attempt id |
| `payload` | `dict[str, Any]` | JSON-serializable; no secrets |

**Mapping:**

| Named op | Canonical artifact |
|----------|-------------------|
| `turn.start` / `turn.end` | `Run` / `NodeRun` lifecycle |
| `request.send`, `stream.consume` | `Invocation` (model egress) |
| `tool.intent.log` | Attempt record **before** `tool.execute` |
| `tool.execute` | Tool effect; must reference prior intent record id |
| `spend.record` | Quota / invocation usage terminalization |

**`ToolCallDecodeResult`:**

- `ok: bool`
- `args: dict[str, Any] | None` — set only when `ok`
- `error_code: Literal["truncated", "invalid_json", "schema_mismatch"] | None`
- On `not ok`, agent loop MUST NOT call the tool; MUST emit `error.requery` or end turn per autonomy.

**Turn loop home (target):** `maistro.builders` in **`maistro-core`** (interactive
turn + tool dispatch). `CanonicalInteractiveTurnExecutor`, `maistro` CLI, **`maistro-rsi`**,
and **`maistro-evolve`** share one inventory via `named_ops` — not parallel copies in other
wheels. Legacy `maistro_bootstrap.builders` was retired; bootstrap is installer-only.

### 2. Model pack schema, compiler, trust tiers (v1.0 foundation → v1.1 Refinery)

**Module home (target):** `packages/maistro-core/src/maistro/builders/packs/`

**`ModelPackManifest`** (Pydantic `model_config = ConfigDict(extra="forbid")`):

| Field | Required | Description |
|-------|----------|-------------|
| `id` | yes | Stable pack id |
| `extends` | no | Parent pack id; max depth 3; cycle rejected at compile |
| `worker` | no | Default worker binding (`frank`, `mason`, …) |
| `trust` | yes | `verified` \| `inferred` |
| `tools_allow` | no | Tool names; omitted = pack default |
| `sections` | yes | Map of logical name → markdown file path relative to pack dir |

**`AdapterProfile`** (compiled output):

- `cache_key: str` — SHA-256 over normalized manifest + file contents + harness version string
- `wire: dict[str, Any]` — model-family quirks (effort map, response format hints)
- `system_prompt_resolved: str`
- `trust: Literal["verified", "inferred"]`

**Trust rules:**

- Gateway-discovered model with **no** verified pack → compile **inferred** profile; effective
  execution context cap = CONVERSATION + read-only tools; mutating tools require `ask` and MUST NOT
  run in `auto` autonomy.
- Verified pack promotion: `CandidateChange` scope `routing_config` (or family agreed in
  ADR-100126-a9c4 mapping) + `PromotionApproval`; optional evolve `PromotionPolicy` when pack
  tied to genome eval.

**`PackRefinery` (v1.1):**

```python
@dataclass(frozen=True)
class PackTelemetryBatch:
    permission_denies: int
    human_edits_after_agent: int
    compaction_events: int
    routing_anomalies: int


def harvest_pack_proposals(batch: PackTelemetryBatch, *, pack_id: str) -> list[PackDiffProposal]:
    """Derive candidate markdown/yaml diffs; never write registry directly."""
```

Proposals surface as `CandidateChange` for human edit + eval before activation.

### 3. Permission grammar, compound bash, hunk approval (v1.1, M2)

**Module home (target):** `packages/maistro-core/src/maistro/security/sentinel/bash_split.py`
(used by Sentinel and core Builders sandbox adapters under `maistro.builders`).

```python
class UnclassifiableBashError(Exception): ...


def split_compound_bash(command: str) -> list[str]:
    """Top-level split; raises UnclassifiableBashError on unterminated quote/paren."""


def verdict_for_command(
    fragments: list[str],
    *,
    rule_engine: PermissionRuleEngine,
) -> Literal["deny", "ask", "allow"]:
    """Most-restrictive-wins across fragments."""


def intersect_permissions(parent: PermissionTable, lane: PermissionTable) -> PermissionTable:
    """Lane grants cannot exceed parent; explicit deny in either ⇒ deny."""
```

**`HunkDecision`:** `accept` \| `reject` \| `edit` per unified-diff hunk; `apply_selected_hunks`
runs `git apply --check` per selected hunk before apply (SPEC-200 AC-7 extended).

### 4. Delivery matrix

| Slice | Milestone | Packages | Blocks v1.0 tag? |
|-------|-----------|----------|------------------|
| Named ops + RunStore wiring + strict decode | v1.0 M1/M3 | `maistro-core` | Yes — execution spine |
| Model pack schema + validator + inferred cap | v1.0 M1/M3 | `maistro-core` | No — can ship read-only enforcement behind flag |
| Pack compiler in runtime + RSI bridge | v1.1 M2 | `maistro-core`, `maistro-rsi` (consumer) | N/A |
| Pack Refinery harvest + promotion UX | v1.1 M2 | `maistro-core`, `hive-conductor` Attention | N/A |
| Compound bash + intersect + realpath | v1.1 M2 | `maistro-core` (sandbox + Sentinel) | N/A |
| Per-hunk approval (CLI + Workspaces) | v1.1 M2 | `maistro-core` CLI, `hive-conductor` | N/A |
| Evolve / benchmark harness integration | v1.1 M2 | `maistro-evolve` (consumer of core Builders) | N/A |

## Acceptance criteria

```gherkin
Feature: Builders named-ops and strict tool decode

  @AC-1
  Scenario: Tool intent is logged before execution
    Given an interactive builders turn with a pending bash tool call
    When the runtime executes the tool
    Then an Attempt record with op tool.intent.log exists with timestamp strictly before tool.execute
    And the intent record lists tool name and args digest

  @AC-2
  Scenario: Malformed tool JSON does not run with empty args
    Given a model response whose tool arguments are invalid JSON
    When toolcall.decode runs
    Then ok is false and no tool handler is invoked
    And the turn records error_code invalid_json

  @AC-3
  Scenario: Identical tool call loop is bounded
    Given IDENTICAL_CALL_LIMIT is 3
    When the same tool name and args digest occur 4 times in one turn without state change
    Then the turn ends failed before MAX_STEPS_PER_TURN if needed
```

```gherkin
Feature: Model packs and inferred trust cap

  @AC-4
  Scenario: Inferred pack cannot auto-run mutating tools
    Given a model resolved only to an inferred AdapterProfile
    And autonomy is auto
    When the agent requests a write_file action
    Then permission.check returns ask or deny and the file is not written

  @AC-5
  Scenario: Pack compile cache key changes when prompt body changes
    Given two pack directories identical except one section markdown byte
    When both are compiled with the same harness version
    Then the two AdapterProfile cache_key values differ

  @AC-6
  Scenario: Pack inherits with depth cap
    Given pack C extends B extends A extends root
    When validating pack C
    Then validation fails with cycle or depth exceeded
```

```gherkin
Feature: Compound bash and permissions

  @AC-7
  Scenario: Compound command uses most restrictive fragment verdict
    Given fragment one is allow and fragment two is deny for bash
    When verdict_for_command runs on "echo ok && rm -rf ."
    Then the result is deny

  @AC-8
  Scenario: Unclassifiable bash fails closed headless
    Given a command with unterminated single quote
    When split_compound_bash runs
    Then UnclassifiableBashError is raised
    And headless mode maps that to deny without executing

  @AC-9
  Scenario: Child lane cannot widen parent permissions
    Given parent denies tool git_push and lane allows git_push
    When intersect_permissions runs
    Then effective table denies git_push
```

```gherkin
Feature: Hunk approval and Pack Refinery

  @AC-10
  Scenario: Rejected hunks are omitted from apply
    Given a diff with hunks H1 and H2
    And the operator accepts H1 only
    When apply_selected_hunks runs with confirmed true
    Then only H1 changes appear on the target branch

  @AC-11
  Scenario: Refinery proposes diff on human-edit signal
    Given PackTelemetryBatch with human_edits_after_agent greater than zero
    When harvest_pack_proposals runs
    Then at least one PackDiffProposal references edit-format or equivalent section

  @AC-12
  Scenario: Refinery proposal does not activate without promotion record
    Given a harvested PackDiffProposal
    When no PromotionApproval exists for the candidate
    Then activate_pack or equivalent registry write refuses with governance error
```

### Test mapping

| AC | Primary test module |
|----|---------------------|
| AC-1, AC-2, AC-3 | `packages/maistro-core/tests/builders/test_named_ops_turn.py` |
| AC-4, AC-5, AC-6 | `packages/maistro-core/tests/builders/test_model_pack_schema.py` |
| AC-7, AC-8, AC-9 | `packages/maistro-core/tests/builders/test_compound_bash.py`, `test_compound_bash_properties.py` |
| AC-4 (dispatch) | `packages/maistro-core/tests/builders/interactive/test_inferred_pack_dispatch.py` |
| AC-10 | `packages/maistro-core/tests/builders/test_hunk_approval.py` |
| AC-11, AC-12 | `packages/maistro-core/tests/builders/test_pack_refinery.py` |

Property tests (Hypothesis): malformed tool JSON strings (AC-2); adversarial bash strings
for splitter (AC-7, AC-8). Each property test MUST include a revert test that fails if the
guard is deleted (tautology hunt discipline).

## Testing

- Unit tests per table above; run scoped:
  `uv run pytest packages/maistro-core/tests/builders/ -q`
- Coverage gate (≥95% on SPEC implementation modules, excludes full `agent_loop`):
  `bash scripts/check-spec-121526-coverage.sh`
- Integration: one interactive turn through `CanonicalInteractiveTurnExecutor` with fake LLM
  asserting Run + Attempt op ordering (AC-1).
- Sandbox + `bash_split` integration tests live under `packages/maistro-core/tests/builders/`
  once sandbox adapters move off the deprecated bootstrap tree (AC-7).

## Open questions

- Whether `routing_config` or a new `PromotionScope` value labels pack promotion in
  ADR-100126-a9c4 (default: `routing_config` until governance ADR amended).
- Flag name for v1.0 inferred-pack enforcement default-on vs opt-in during M1 soak.

## AC state

<!-- ac-state: proven AC-1 - packages/maistro-core/tests/builders/test_named_ops_turn.py::test_tool_intent_is_logged_before_execute_runs_dispatch -->
<!-- ac-state: proven AC-2 - packages/maistro-core/tests/builders/test_named_ops_turn.py::test_malformed_json_never_invokes_dispatch -->
<!-- ac-state: proven AC-3 - packages/maistro-core/tests/builders/test_named_ops_turn.py::test_identical_tool_call_loop_fails_on_fourth_repeat -->
<!-- ac-state: proven AC-4 - packages/maistro-core/tests/builders/interactive/test_inferred_pack_dispatch.py::test_inferred_pack_env_blocks_write_file_without_touching_disk -->
<!-- ac-state: proven AC-5 - packages/maistro-core/tests/builders/test_model_pack_schema.py::test_cache_key_changes_when_section_body_changes -->
<!-- ac-state: proven AC-6 - packages/maistro-core/tests/builders/test_model_pack_schema.py::test_pack_chain_rejects_depth_beyond_three -->
<!-- ac-state: proven AC-7 - packages/maistro-core/tests/builders/test_compound_bash.py::test_compound_command_most_restrictive_fragment_wins -->
<!-- ac-state: proven AC-8 - packages/maistro-core/tests/builders/test_compound_bash.py::test_headless_maps_unclassifiable_to_deny_without_exec -->
<!-- ac-state: proven AC-9 - packages/maistro-core/tests/builders/test_compound_bash.py::test_child_lane_cannot_widen_parent_tool_grant -->
<!-- ac-state: proven AC-10 - packages/maistro-core/tests/builders/test_hunk_approval.py::test_only_accepted_hunks_land_in_worktree -->
<!-- ac-state: proven AC-11 - packages/maistro-core/tests/builders/test_pack_refinery.py::test_refinery_emits_edit_format_proposal_on_human_edits -->
<!-- ac-state: proven AC-12 - packages/maistro-core/tests/builders/test_pack_refinery.py::test_activation_without_approval_refuses -->

## References

- [ADR-121526-610a](../adr/ADR-121526-610a-builders-harness-architecture.md)
- [SPEC-200](SPEC-200-builders-safety-layer.md)
- [SPEC-201](SPEC-201-builders-dag-runtime.md)
- [ADR-100126-a9c4](../adr/ADR-100126-a9c4-one-governed-promotion-contract.md)