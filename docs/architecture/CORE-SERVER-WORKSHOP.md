# Core, server and Workshop

**Owner direction, 2026-12-28.** This is the target shape of the product. Where an
older document tells you to extend, rename or move Hive Conductor, this document
takes precedence.

## The three layers

| Layer | Package | What belongs there |
|---|---|---|
| Core | `packages/maistro-core` | Functionality that a CLI or an API can use: domain behavior, stores, execution, policy and the persistent agent. |
| Server | `packages/maistro-server` | The full API surface and the functionality that allows a UI to be built on it: routes, sessions, transport, and starting background work. |
| Workshop | `packages/maistro-workshop` | mAIstro's Workshop, the UI implementation. |

Optional capability packages such as `maistro-canvas`, `maistro-design`, catalog and
commerce keep their own domain behavior. They implement core protocols, are exposed
through `maistro-server`, and contribute UI to Workshop.

## How to build it

1. **Build new.** Each capability is reimplemented in its layer, using what was
   learned from building Hive Conductor and from trying to fix it.
2. **Use Hive Conductor as the checklist.** `packages/hive-conductor` records what
   the product has to be able to do. Before a capability is dropped, either
   reimplement it in its layer or record an explicit disposition for it.
3. **Do not extend, rename or move Hive Conductor.** New product functionality does
   not go into `packages/hive-conductor`. Renaming it, or moving its code into the
   new packages, does not satisfy this direction.
4. **Keep one authority.** Workshop holds presentation state only. `maistro-server`
   exposes core behavior and does not grow a second copy of it. UI, agent and API
   callers go through the same core operations.

## What this corrects

- The `core.host` and `core.shell` split described for #2860 and #2862 was meant to
  be this start from nothing. It was carried out as a rename of Hive Conductor.
  Read `core.host` as `maistro-server` and `core.shell` as `packages/maistro-workshop`,
  with domain behavior in `maistro-core`.
- Plans to move the Hive Conductor frontend into `packages/maistro-workshop`, or to
  port its backend route by route, are superseded. Those inventories remain useful
  as the checklist.
- The Workspace cutover plans keep their seam contracts: one principal, default-deny
  routes, a typed client, durable audit and durable effects. The place those
  contracts are met is the new stack.

## Where the work is tracked

- [#3220](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3220): persistent
  agent and Workshop rebuild. The cutover path is W0 contracts (#3229), W1 durable
  agent (#3231), W2 walking skeleton (#3232), W3 reconciliation (#3233) and W4
  Workshop and cutover (#3234).
- [#2860](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2860) and
  [#2862](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2862): Workshop
  layers, shell boundary, widget registry and patterns.
- [#1046](https://github.com/Agent-StrongHold/Project-mAIstro/issues/1046) and
  [#804](https://github.com/Agent-StrongHold/Project-mAIstro/issues/804): composition
  and agent reconciliation requirements that the new stack carries.

The persistent-agent specification, `docs/architecture/persistent-agent.md`, is on
[PR #3196](https://github.com/Agent-StrongHold/Project-mAIstro/pull/3196) and is not
on `develop` yet.

## Checklist sources

| Source | What it inventories |
|---|---|
| [FEATURE-PARITY-MATRIX.md](FEATURE-PARITY-MATRIX.md) | Product features and their UI, API and CLI entry points |
| [M3-E-EXTRACTION-INVENTORY.md](M3-E-EXTRACTION-INVENTORY.md) | Hive Conductor pages and the functions they serve |
| [PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md](PROJECT-FIRST-MODULE-MIGRATION-INVENTORY.md) | Capabilities to carry into Project compositions |
| [WORKSPACE-RETIREMENT-DELETE-MAP.md](WORKSPACE-RETIREMENT-DELETE-MAP.md) | Legacy pages and their dispositions |
| [CONDUCTOR-PERSISTENCE-MAP.md](CONDUCTOR-PERSISTENCE-MAP.md) | Hive Conductor state and its durability |
| [WORKSPACE-DATA-OWNERSHIP-MAP.md](WORKSPACE-DATA-OWNERSHIP-MAP.md) | Owners of Workspace data |
| [CONVERGENCE-MATRIX.md](CONVERGENCE-MATRIX.md) | Subsystem ownership and convergence status |
| [route-inventory.md](../../packages/hive-conductor/docs/route-inventory.md) | Hive Conductor UI routes |

`docs/architecture/BACKEND-CONSOLIDATION.md` and
`docs/architecture/CORE-VS-SERVER-PLACEMENT.md` on PR #3196 inventory Hive
Conductor's routes and services. Use them as checklist input.

## Current state

`packages/hive-conductor` is still the only runnable product UI in this tree, and
`packages/maistro-workshop` has not been created on `develop`. Documents that
describe what ships today still describe Hive Conductor. That describes the present
state and does not change the direction above.

Hive Conductor is also the only process that currently drives product graph
execution, goal reconciliation and admitted-Run execution. Those drivers need a home
in the new stack before Hive Conductor is removed.

## Acceptance

The build contract is
[SPEC-122926-caf2](../specs/SPEC-122926-caf2-workshop-cutover-acceptance.md),
which implements
[ADR-122926-bda0](../adr/ADR-122926-bda0-core-server-workshop-cutover.md).
A cutover claim needs SPEC-122926-caf2 AC-1 through AC-16 proven with Hive
Conductor absent. M1 proves the API criteria. M3 proves the Workshop screens
and the Hive-absent certification.
