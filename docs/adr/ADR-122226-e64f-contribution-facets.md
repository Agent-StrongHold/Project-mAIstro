---
id: ADR-122226-e64f
title: "Contribution facets — a Workshop contribution declares its contract as four independently versioned facets (contract / server / worker / web), each type-checked against the installed host"
repo: maistro-engine
kind: adr
layer: UserClient
status: Proposed
created: 2026-12-22
history:
  - status: Proposed
    date: 2026-12-22
    reason: "Shape for the §12.2 Workshop contribution contract (W4 #3234); makes AC-22 checkable. Lands with W4 spike S-3."
substrate:
  - maistro-engine#ADR-121326-2861
  - maistro-engine#ADR-120326-b51e
implements: []
related:
  - maistro-engine#ADR-122226-567f
  - maistro-engine#ADR-122226-bc61
  - maistro-engine#ADR-121926-e6f9
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests: []
---

# ADR-122226-e64f — Contribution facets

**Status:** Proposed. Lands with W4 spike S-3 (#3234). Evidence and adopter's notes:
`docs/architecture/reviews/2026-12-22-collaboration-primitives.md` §2.3.

## Context

Spec §12.2 lists what every Workshop contribution declares: data access, operations,
authorization, events, rendering, layout, version compatibility, state ownership, resource
limits. `ADR-121326-2861` makes the composition runtime, template store, importer/exporter and
widget registry core contracts. `ADR-121926-e6f9` makes operation descriptions portable with
host-enforced transport. None of them say in what **shape** a contribution declares those nine
things — and shape is the difference between a contract that can be *checked* and one that can
only be *documented*.

AC-22 says "the persistent agent and the UI operate on the same authorized capabilities." That
is only testable if a contribution states, separately, what it *renders* and what it *submits*,
and the host can verify that every submitted operation names an authority.

## Decision

A contribution declares its contract as **four facets**, each an independently versioned surface
against the host's `/v1/<facet>` API:

| Facet | Runs in | Declares | May |
|---|---|---|---|
| `contract` | everywhere | kinds, operations, **required ticks** (ADR-122226-567f), events, contract version | nothing at runtime — it is the type |
| `server` | server | data access, state ownership, which authorization answers it consumes | read answers; never roles |
| `worker` | session worker | long work, tool execution, resource limits | run within its declared limits |
| `web` | browser | rendering, layout, the operations it submits | **ask the answer** for what it may render; never assume a tick |

1. **A facet that submits an operation MUST name the tick it requires.** A facet that renders
   MUST NOT hold a tick — it asks the answer and renders what the answer permits. This single
   rule is what makes AC-22 checkable.
2. **Facets are versioned against the host independently.** A `contract` bump is a new epoch
   (ADR-122226-bc61), never a silent reinterpretation of an existing one.
3. **A contribution type-checks from outside the repository** against an installed host, and
   runs its tests against that host (`testPlugin`-style: one facet built as production builds it;
   `testServer`-style: the real server with the plugin under test). This is the gate that keeps
   "every contribution declares a contract" from becoming "every contribution is in-tree."
4. The `contract` facet is the one the composition runtime (§12.1), the agent's capability
   surface (§10.1 — no privileged cognitive path) and the transport adapter (§12.4) all read.
   One declaration, three consumers.

### Consequences

- The agent's tools for a contribution are *derived* from its `contract` facet — the agent
  cannot reach an operation the contract did not declare, which is §10.1 made structural in the
  same way ticks make §10.2 structural.
- `hot reload` is per facet: a `web` edit is a reload; a `contract` edit is a version bump and an
  epoch; a host (base) edit is "restart needed" and must be *named* as such, not papered over.
- Third-party contributions become possible without weakening AC-22: they type-check against the
  host, and the host refuses an operation whose tick the contract did not name.
- Existing `ADR-121326-2861` contracts are unchanged; facets are their packaging.

## Status and obligations

- **Proposed** until spike S-3 (W4): re-express one existing widget as four facets against a
  stub host, type-checked from outside the repo. Verdict: does the shape fit the existing
  Workshop core-protocol ADRs **without amendment**? If it needs one, the spike says which.
- On Acceptance, `tests` names the conformance suite (`test_workshop_conformance.py` is the
  natural home) that asserts: (a) a `web` facet holding a tick fails the build; (b) an operation
  with no tick in `contract` is refused by the host; (c) a `contract` version bump refuses the
  old epoch.

## Alternatives considered

- **One monolithic manifest** (what §12.2 reads as today). Cannot be type-checked per surface;
  a `web`-only change re-versioned the whole contribution; the host cannot tell a render from
  a submit.
- **Manifest + free-form code, no facets.** What plugin systems usually devolve into. The host
  can check the manifest and nothing else; AC-22 becomes documentation.
- **Per-facet *languages*** (DSL for server, DSL for web). Rejected as scope: facets are
  TypeScript/Python surfaces against typed host APIs; the type system is the DSL.

## References

- Pi Roam `README.md` (plugin API `/v1/<facet>`, `testPlugin` / `testServer` / `openPage`, "an
  edit of the base is never loaded live: the apply names its files as restart needed");
  `packages/chord/README.md` (plugins with hot reload across processes).
- Spec `docs/architecture/persistent-agent.md` §10.1, §12.1, §12.2, §12.4, §13.3.3.
- #3234 (W4 spike), #3229 (W0 contract), #3230 (AC-09, AC-22).
