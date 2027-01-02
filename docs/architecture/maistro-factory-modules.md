# maistro-factory: canonical term and module ownership

> **Owner direction (2026-12-28):** [Core, server and Workshop](CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement.

**Canonical product term:** `maistro-factory` (owner naming decision,
2026-12-02, [issue #2625](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2625)).
Same naming-decision pattern as Arrangement (#783): this document records the
canonical term and module ownership. It renames no published API and starts no
migration; the live fleet keeps operating under its current names until
maistro-factory modules land — the contract modules named below are that
landing.

## The four concepts and their module shape

The owner taxonomy comment on #2625 distinguishes four areas that must not be
conflated:

| Concept | maistro-factory module shape |
|---|---|
| Factory | the user-facing featureset: workspace-scoped multi-agent build orchestration |
| Fleet | operational reference implementation (stays live; informs behavior, never imported as product code) |
| Fleet tooling | reusable control-plane mechanics (certification gates, dependency verification, even-burn routing, ledger reconciles) graduated into maistro-factory internals |
| Fleet comms | the coordination surface (owner digest, escalation contract, decision relay, agent-to-agent handoffs); graduates separately per #2627 |

## What has landed: the machine contracts

`packages/maistro-core/src/maistro/factory/` ships the contract layer the
fleet's operational scars force. Each module is a pure predicate over evidence
records — no runtime wiring, no scheduler, no lifecycle:

| Module | Fleet scar (#2625) | Contract |
|---|---|---|
| `certification.py` | premature merges (scar 3), ledger-drift certification (scar 1) | certification = named contract replayed at a pinned develop SHA + named adversarial verifier + finish_reason-complete artifact; claim-stake artifacts cannot certify; an AC count is not a contract |
| `dependency_gates.py` | gate-hold bugs (scar 2) | gates verify machine state (a landing record at a pinned SHA); marker prose never decides a gate |
| `completion.py` | harness-as-measurement (scar 4) | evals are complete at `finish_reason=stop`; a truncated run is an absent measurement, not a low score; cost is a column with its own reader, never a quality penalty |
| `bindings.py` | dead-gateway bypass (scar 5) | per-family provider bindings are provisioning-mandatory: unset provider fields fail loudly instead of silently funneling traffic to a default |
| `ledger_reconcile.py` | ledger drift (scar 1) | close-at-merge is mandatory and the ledger is sweepable: one predicate lists merged work whose closure evidence is missing |

Tests live beside the module per scar class under
`packages/maistro-core/tests/factory/` (see the
[2625 inventory note](../testing/inventory-notes/README.md) (folded slug `2625-maistro-factory-contracts`)).
Contract-based acceptance follows
[ADR-032](../adr/ADR-032-contracts-as-acceptance-criteria.md); the
close-at-merge standard follows the #1199 precedent that certification is
contract-based, not AC-count-based.

## Boundaries the contracts preserve

- **No second execution authority.** Canonical execution remains
  `Goal -> Graph -> Run -> NodeRun -> Attempt`. The factory predicates read
  evidence produced by that spine; none of them schedules, owns, replays, or
  re-classifies it. The surface tests pin this structurally: no factory export
  is an `Enum` (no lifecycle vocabulary) and no export name reads as an
  execution entry point.
- **The Fleet is reference, never import.** The fleet tooling repo stays the
  live behavioral source; maistro-factory graduates its *mechanics*, not its
  code.
- **The Factory's agents run under existing governance.** Per #783/#21/#116,
  Factory agents may run under Evolve governance; maistro-factory is not a
  second promotion ledger.

## Follow-up integration path

The contract modules are classified inactive contract leaves in
`scripts/check-reachability.py` (the #1893 precedent): nothing imports them
from a process entry point yet. The separately reviewed integrations that
prune those classifications are:

- product slices wiring certification/dependency evidence into build
  orchestration flows (Factory featureset),
- even-burn quota routing and per-family bindings graduates (Fleet tooling),
- the coordination surface (Fleet comms, #2627).

Placement on the release roadmap is pending the #453 roadmap control-plane;
the epic is filed milestone-less by owner directive.
