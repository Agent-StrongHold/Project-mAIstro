# Documentation map

**Start here** for planning and architecture; use the registry CLI for ADR/spec validation.

| | |
|---|---|
| Repo overview | [`README.md`](../README.md) |
| Release contract | [`ROADMAP.md`](../ROADMAP.md) |
| Item backlog | [`BACKLOG.md`](../BACKLOG.md) |
| How to contribute | [`CONTRIBUTING.md`](../CONTRIBUTING.md) |
| CI / ratchets | [`quality-gates.md`](quality-gates.md) |

## Authority hierarchy

When documents disagree, resolve in this order:

1. **[ROADMAP.md](../ROADMAP.md)** — release horizons and v1.0 contract, including the [core, server and Workshop](architecture/CORE-SERVER-WORKSHOP.md) product direction
2. **[BACKLOG.md](../BACKLOG.md)** — item-level work (`engine-NNN`, `conductor-NNN`, …)
3. **[architecture/WORKSPACE-CUTOVER-PLAN.md](architecture/WORKSPACE-CUTOVER-PLAN.md)** — cutover seam contracts, now met by the new stack (page-shape authority superseded by project-first composition below)
4. **[architecture/PROJECT-FIRST-WORKSPACE-COMPOSITION.md](architecture/PROJECT-FIRST-WORKSPACE-COMPOSITION.md)** — canonical Projects tabs, Home scope, and module/widget composition (supersedes page-per-capability navigation in the cutover plan)
5. **Accepted ADRs** in [adr/](adr/) — architectural decisions (front matter is canonical)
6. **SPECs with AC Defined** in [specs/](specs/) — implementation contracts
7. **[quality-gates.md](quality-gates.md)** + **[architecture/CONVERGENCE-MATRIX.md](architecture/CONVERGENCE-MATRIX.md)** — what CI enforces

[architecture/OWNER-DECISIONS.md](architecture/OWNER-DECISIONS.md) records dated owner decisions. Where an older record disagrees with a decision, the decision takes precedence until that record is updated.

[architecture/M1-INVARIANT-AUDIT.md](architecture/M1-INVARIANT-AUDIT.md) is the first M1 invariant pass. It maps required invariants to open work and is not closeout evidence.

Historical snapshots ([DECISION-BACKLOG.md](adr/DECISION-BACKLOG.md), folded slugs in [testing/inventory/baseline.json](testing/inventory/baseline.json)) are audit trails, not current truth. New per-change suite deltas still land as one note under [testing/inventory-notes/](testing/inventory-notes/).

## Folder guide

| Folder | Purpose |
|--------|---------|
| [adr/](adr/) | Architecture Decision Records + [ADR-INDEX.md](adr/ADR-INDEX.md) |
| [specs/](specs/) | Engine design specs + [README.md](specs/README.md) |
| [architecture/](architecture/) | Cutover plans, convergence matrix, persistence maps, interaction assurance, factory modules |
| [ci/](ci/) | Branch protection, merge queue, autonomous merges, ratchets |
| [install/](install/) | Bootstrap, Copier answers, deployment topology |
| [product/](product/) | Terminology, deployment stance, Design Studio |
| [security/](security/) | Identity/sandbox matrices, rendering hardening, DAG-shape admission |
| [testing/](testing/) | Suite inventory, durable proof schemas, conformance evidence; per-change deltas fold into [inventory/baseline.json](testing/inventory/baseline.json) |
| [extensions/](extensions/) | Extension SDK boundary: authoring guide, manifest reference, lifecycle, capabilities |
| [persistence/](persistence/) | Durable vs ephemeral container state |
| [research/](research/) | M8 research program ([README](research/README.md)) — research notes, not governance |
| [exploratory-sessions/](exploratory-sessions/) | Manual probing session logs |
| [benchmarks/](benchmarks/) | Routing and workload baseline JSON |
| [fleet/](fleet/) | Fleet surface-cap policy |
| [operations/](operations/) | Operational runbooks (e.g. PI foremen) |
| [api/](api/) | HTTP route contract inventory |
| [planning/](planning/) | Epic decision-gate docs (e.g. [`epic-2704-decision-gates.md`](planning/epic-2704-decision-gates.md)); slice work lives on GitHub — see [`epic-slice-issues-created.json`](planning/epic-slice-issues-created.json) (`tools/create_epic_slice_issues.py`) |
| [coordination/](coordination/) | Cross-team coordination drafts |

Root guides: [WAYS-OF-WORKING.md](WAYS-OF-WORKING.md), [quality-gates.md](quality-gates.md), [EXPLORATORY-TESTING.md](EXPLORATORY-TESTING.md).

## Product naming

**mAIstro's Workshop** is the product UI, built in `packages/maistro-workshop` over `maistro-server` and `maistro-core`. **Hive Conductor** (`packages/hive-conductor`) is the existing app and the checklist for that rebuild; see [architecture/CORE-SERVER-WORKSHOP.md](architecture/CORE-SERVER-WORKSHOP.md) and [product/TERMINOLOGY.md](product/TERMINOLOGY.md).

## Validation commands

```bash
uv run python scripts/check-backlog-consistency.py
uv run python scripts/check-adr-index.py          # index ↔ ADR front matter
uv run python -m maistro_registry.cli lint .
uv run python scripts/check-convergence-matrix.py
```

## Ephemeral vs durable docs

- **Durable:** ADRs, SPECs, architecture/, ci/, product/, root guides
- **Ephemeral (CI-owned):** `testing/inventory-notes/` — one note per suite-count delta when a PR records a change; folded counts live in `testing/inventory/baseline.json`
- **Removed:** `docs/analysis/` — content merged into [architecture/CONVERGENCE-MATRIX.md](architecture/CONVERGENCE-MATRIX.md), [ROADMAP.md](../ROADMAP.md), and git history; `docs/ui/` model-eval dumps removed (git history retains samples)