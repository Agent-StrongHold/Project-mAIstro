---
id: ADR-121526-610a
title: "Builders harness architecture — named-ops spine, model packs, and strict permissions"
repo: maistro-engine
kind: adr
status: Accepted
created: 2026-12-15
accepted: 2026-12-15
history:
  - status: Proposed
    date: 2026-12-15
  - status: Accepted
    date: 2026-12-15
substrate:
  - maistro-engine#ADR-090
  - maistro-engine#ADR-100126-a9c4
  - maistro-engine#ADR-072726-0d6b
implements: []
related:
  - maistro-engine#ADR-088
  - maistro-engine#ADR-099
  - maistro-engine#ADR-070126-6386
  - maistro-engine#SPEC-180
  - maistro-engine#SPEC-200
  - maistro-engine#SPEC-201
  - maistro-engine#SPEC-278
  - maistro-engine#SPEC-121526-2cb5
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-core/tests/builders/test_named_ops_turn.py
  - packages/maistro-core/tests/builders/test_compound_bash.py
  - packages/maistro-core/tests/builders/test_model_pack_schema.py
  - packages/maistro-core/tests/builders/test_hunk_approval.py
layer: Ability
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121526-610a: Builders harness architecture — named-ops spine, model packs, and strict permissions

> **Owner direction (2026-12-28):** [Core, server and Workshop](../architecture/CORE-SERVER-WORKSHOP.md) sets where this work lands. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement.

## Context

Maistro **Builders** (`maistro.builders` in **`maistro-core`**) is the engineering
workflow runtime: contract-first specs (ADR-090), a DAG with verify-and-revise
gates (ADR-099), ephemeral worktree safety (SPEC-200), and an interactive ReAct
session (SPEC-201).

**Package boundaries (normative):**

| Package | Role for Builders |
|---------|-------------------|
| **`maistro-core`** | Canonical library: orchestrator, DAG, `interactive.py`, named ops, model packs, tool dispatch, sandbox protocols and default adapters, CLI TUI entry that calls core. |
| **`maistro-evolve`** | Tournament / genome optimization **consumer** — imports `maistro.builders` and fitness harnesses; does not own turn or sandbox policy. |
| **`maistro-rsi`** | Recursive self-improvement **consumer** — isolated sandboxes and autorun; calls core Builders APIs for apply-patch / validation turns; does not own turn spine. |
| **`maistro-bootstrap`** | **Installer only** ([SPEC-180](../specs/SPEC-180-maistro-install-bootstrap.md)): `maistro-install`, plans, materialize. Must not grow new Builders runtime code. |
| **`hive-conductor`** | Workspaces product: UI and HTTP wiring over core + server. |

**Migration (complete):** `maistro_bootstrap.builders` was removed; interactive
runtime lives under `maistro.builders` in `maistro-core`. RSI, evolve, and the
`maistro builders` CLI import core only. `maistro-bootstrap` remains installer-only.

Parallel work on an external **model-config-centric coding harness** (Kyber packs,
named-ops turn inventory, compound-bash permission splitting, eval-gated pack
promotion, Pack Refinery telemetry) demonstrated patterns that directly address
Maistro Builders gaps without importing vendor-specific auth, macOS-only seatbelt,
or unwired in-memory durability.

v1.0 release contract ([`ROADMAP.md`](../../ROADMAP.md)) requires a single
canonical execution spine (`RunStore`, no parallel durability for new work — M1)
and trustworthy Workspaces surfaces (M3). v1.1 (M2) delivers the security cage
(Warden/Sentinel) on the Workspace Agent path. This ADR commits Builders
evolution to **v1.0 and v1.1 only** — not deferred to v1.2 Evolution UI.

## Decision

Adopt three pillars for Builders, with delivery split by milestone. Normative
interfaces, acceptance criteria, and delivery matrix live in
[`SPEC-121526-2cb5`](../specs/SPEC-121526-2cb5-builders-named-ops-packs-and-permissions.md).

### Pillar 1 — Named-ops turn spine (v1.0, M1/M3)

Unify interactive Builders execution behind a **finite named-ops state machine**
(`turn.start` through `turn.end`) implemented in **`maistro.builders`**
(`interactive.py`, turn loop, and tool dispatch modules). All callers — CLI,
`CanonicalInteractiveTurnExecutor`, **`maistro-rsi`**, and **`maistro-evolve`**
benchmarks — use the same core entrypoints.

- Each op transition is logged and maps onto canonical
  `Goal → Graph → Run → NodeRun → Attempt` (`RunStore`, `InvocationStore`).
- **Log-before-world:** persist tool intent (name + args digest) before invoking
  any mutating tool or sandbox command.
- **Loop discipline:** hard per-turn step cap and identical consecutive tool-call
  detection; excess stops the turn as failed, not silent spin.
- **Strict tool-call decode:** malformed or truncated JSON arguments MUST NOT
  execute as empty `{}`; the turn records a structured error and feeds it back
  to the model or halts under autonomy policy.

Core owns workflow identity **and** the interactive turn adapter (LLM + sandbox
behind protocols). Downstream packages supply **their** isolation (RSI microVM,
evolve harness fixtures), not a parallel ReAct loop in another wheel.

### Pillar 2 — Declarative model packs and Pack Refinery (v1.0 foundation, v1.1 completion)

Replace flat `(worker, stage, version)` prompt dicts and env-tier model aliases
with **Model Packs**: schema-validated YAML + sectioned Markdown, compiled to a
content-addressed `AdapterProfile` (wire quirks, tool-call parsing, allowed tools,
worker/stage binding).

- **v1.0:** Pack schema, validator, inferred-pack **trust cap** (`read-only` /
  `ask` only for dynamically discovered models without a verified pack).
- **v1.1:** Full compiler integration into Builders runtime and RSI
  `make_builders_apply_patch`; **Pack Refinery** harvests interactive telemetry
  (Sentinel denies, human-edits-after-agent-edits, compaction signals, routing/spend
  anomalies) into candidate pack diffs.
- Promotion of pack changes uses **`maistro.governance.promotion`** (ADR-100126-a9c4)
  and evolve's `PromotionPolicy` where applicable — surfaced through existing
  Workspaces Attention / builders confirm UX; **never auto-promote**.

Alignment with `FixerGenome` (evolve) and `CapabilityProfile` (SPEC-278) is
schema-level: packs are the artifact Builders executes; genomes may reference
pack ids without duplicating prompt bodies.

### Pillar 3 — Compound-bash splitting, permission grammar, per-hunk approval (v1.1, M2)

Extend **Sentinel** and core Builders **sandbox** adapters (SPEC-200; target module
home under `maistro.builders`, not the installer package) for shell and patch
governance on the Workspace Agent / Builders path:

- **Compound-bash splitter:** tokenize top-level `;`, `&&`, `||`, `|`, subshells,
  quotes; evaluate each fragment; **most-restrictive-wins** across
  `deny → ask → allow` rules; unclassifiable syntax fails closed (`ask`
  supervised, `deny` headless).
- **Child lane cap:** spawned DAG or sub-worker lanes receive
  `effective_permissions = intersect(parent, lane)`; lanes cannot expand parent
  grants.
- **Path boundaries:** lexical normalization plus `realpath` before prefix checks;
  symlink escape attempts fail closed.
- **Per-hunk diff approval:** interactive apply uses hunk-level
  accept/reject/edit; full-patch apply without explicit hunk set remains gated
  as today.

Quartermaster contract-first specs, Hypothesis property tests, frozen
`EvaluationObjective`, and Warden quarantine on RSI paths remain authoritative;
this ADR does not weaken them.

### Explicit rejections (public-release posture)

- No vendor-internal gateway auth or host allowlists tied to a single employer.
- Container / microVM isolation remains primary for server and RSI; optional
  host seatbelt-style profiles are out of scope for v1.0/v1.1 unless a separate
  ADR says otherwise.
- No in-memory-only conversation as the sole production durability for Builders
  turns once Pillar 1 lands.
- No silent `{}` fallback on tool JSON parse failure.

## Consequences

### Positive

- Builders gains crash-safe, auditable turns on the same spine as Workspaces
  (M1 convergence).
- Model behavior is versioned, content-addressed, and promotable under one
  governance contract instead of scattered env vars and dicts.
- Shell and patch controls match M2 security cage expectations on the path users
  actually run (`ROADMAP.md` critical path: M1 before M2).

### Negative / trade-offs

- **Migration cost:** move `maistro_bootstrap.builders` into `maistro.builders`,
  retarget **RSI** (`local_loop`, contained validation) and **evolve** (SWE-bench
  examples, genomes) to import core only, then delete bootstrap builders and drop
  `maistro-bootstrap` from RSI's dependency list except for `maistro-install`.
- Compound-bash splitting adds parser maintenance and fuzz-test surface.
- Pack Refinery produces proposals that require human + eval bandwidth; it does
  not remove the need for benchmark gates on evolve.

### Neutral

- ADR-099 stage machine and graph executor remain; named-ops primarily governs
  the interactive/ReAct path and canonical Run admission.
- Best-of-N fusion and non-mutating Arbiter conductor are **not** in scope for
  this ADR; they may follow in a separate decision if v1.1 capacity allows.

## Migration — bootstrap builders → core (phased)

1. **Freeze** — No new policy or named-ops logic under `maistro_bootstrap.builders`;
   land changes in `maistro.builders` (or submodules) in `maistro-core`.
2. **Introduce** — `maistro.builders` modules mirroring today's `TurnRunner`,
   session, sandbox, and LLM callable; bootstrap re-exports with deprecation warnings.
3. **Retarget** — `maistro-rsi` and `maistro-evolve` import from `maistro.builders` only;
   `maistro-core` CLI (`_builders_tui.py`) likewise.
4. **Remove** — Delete `maistro_bootstrap/builders/`; remove bootstrap `[builders]` extra
   if unused; RSI `pyproject.toml` drops `maistro-bootstrap` runtime dependency (install
   remains optional for operators running `maistro-install`).
5. **Tests** — Move bootstrap builders tests under `packages/maistro-core/tests/builders/`;
   keep `packages/maistro-bootstrap/tests/` for SPEC-180 install contract only.

```mermaid
flowchart LR
  subgraph core [maistro-core]
    B[maistro.builders]
  end
  subgraph consumers [consumers]
    RSI[maistro-rsi]
    EV[maistro-evolve]
    HC[hive-conductor]
    CLI[maistro CLI]
  end
  subgraph install [maistro-bootstrap]
    INS[maistro-install]
  end
  RSI --> B
  EV --> B
  HC --> B
  CLI --> B
  INS -.->|no runtime import| B
```

## Out of scope

- v1.2 Evolution UI for pack promotion (confirm cards and Attention suffice for
  v1.1).
- macOS Seatbelt as the default server sandbox.
- Rewriting `packages/rpc` or hive-conductor protocol; UI consumes existing
  Attention APIs.