# Provider independence and integration convergence

[Initiative #3114](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3114) coordinates changes across existing owners. These proposals are for review. The examples do not install, grant authority, or claim provider compatibility.

## Decision register

- [Core owns execution and packages supply operations](../../adr/ADR-121926-d5af-core-owns-execution-and-packages-supply-operations.md)
- [Portable operation descriptions with host enforced transport](../../adr/ADR-121926-e6f9-portable-operation-descriptions-with-host-enforced-transport.md)
- [Independent checkout forge and tracker bindings](../../adr/ADR-121926-e83d-independent-checkout-forge-and-tracker-bindings.md)
- [Version pinned operations and portable project configuration](../../adr/ADR-121926-b398-version-pinned-operations-and-portable-project-configuration.md)
- [Revision bound convergence and retirement evidence](../../adr/ADR-121926-3807-revision-bound-convergence-and-retirement-evidence.md)

## Delivery map

| Workstream | Specification | Dependencies |
| --- | --- | --- |
| [#3115](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3115) Execution and recovery on canonical stores | [SPEC-121926-183c](../../specs/SPEC-121926-183c-fair-deadline-scanning-and-repeatable-settlement-proof.md) | #62, #459, #3113 |
| [#3116](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3116) Converge retained effect paths and dispatch | [SPEC-121926-1a3d](../../specs/SPEC-121926-1a3d-effect-dispatch-across-chat-widgets-and-canvas.md) | #15, #56, #3149 |
| [#3117](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3117) Declarative operation packages and host policy | [SPEC-121926-f3cf](../../specs/SPEC-121926-f3cf-validate-and-execute-data-only-operation-packages.md) | #964, #965, #3016 |
| [#3118](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3118) Replace hardcoded integrations with package contributions | [SPEC-121926-f807](../../specs/SPEC-121926-f807-first-party-integration-migration-and-fulfillment-identity.md) | #3117, #2861, #2864 |
| [#3119](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3119) Independent source control and forge bindings | [SPEC-121926-eaae](../../specs/SPEC-121926-eaae-independent-checkout-and-code-review-conformance.md) | #3117, project bindings |
| [#3120](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3120) Decompose cross-domain functions along existing ownership boundaries | [SPEC-121926-ebb1](../../specs/SPEC-121926-ebb1-extract-configuration-and-operation-resolution-boundaries.md) | Affected operation and its tests |
| [#3121](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3121) Portable configurations, updates and rollback | [SPEC-121926-0ee9](../../specs/SPEC-121926-0ee9-export-rebind-upgrade-revoke-and-roll-back.md) | #2861, #3117 |
| [#3122](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3122) Enforce provider independence and evidence in CI | [SPEC-121926-8713](../../specs/SPEC-121926-8713-evidence-matrix-and-retirement-gate.md) | #3109, #3111, #459 |

## Sequence

Start deadline recovery, route coverage and package validation independently. A clean dispatch boundary and a verified package host allow the first data-only connector to replace its hardcoded path. Preserve the [recorded exception for the inventoried PM polling effects](https://github.com/Agent-StrongHold/Project-mAIstro/issues/55#issuecomment-5912783410) until migrated. Do not infer a general exemption. Keep operator diagnostics and downstream-only launchers explicitly classified.

```mermaid
flowchart TD
  A[Execution repair] --> D[PG restart proof]
  B[Dispatch ownership] --> D
  B --> E[Consumer migration]
  C[Package validation] --> E
  C --> F[Upgrade and rebind]
  G[Project identity] --> H[Forge conformance]
  F --> H
  D --> I[Scope specific closure]
  E --> I
  H --> J[Provider certification]
  E --> J
```

## Read profile fixtures

[The JSON Schema](read-operation.schema.json) describes a proposed artifact referenced by an existing extension envelope. [Jira search](jira-search.json) and [record listing](records-list.yaml) illustrate the same protocol. They are intentionally restricted to bounded GET operations. A literal path segment must be inert. Input slots are logical names, never code. Treat untrusted values as data and validate each against the provider contract. The selected binding supplies an approved origin and credential service. Only the host can materialize a transport request. The host may lower size limits and must apply a deadline, validate response shape and require current authorization. Missing slots fail before transport. No field accepts a header, origin or embedded credential.

The schema cannot enforce trust, stable cursor handling, canonicalization, destination validation, effect classification or policy by itself. The first profile deliberately omits writes, custom authentication and general expressions. Register a reviewed adapter for unsupported behavior.

## Acceptance evidence

For each scenario record the surface, exact head SHA, backend disposition, selected package digest, redacted correlation IDs, expected and observed physical calls, restart point, outcomes and skip counts. Require a failing counterexample before broadening a gate. The core convergence profile, optional adapter certification and independent deployment evidence remain separate decisions.
