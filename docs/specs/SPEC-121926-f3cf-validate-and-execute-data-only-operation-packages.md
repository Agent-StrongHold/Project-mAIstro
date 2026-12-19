---
id: SPEC-121926-f3cf
title: "Validate and execute data only operation packages"
repo: maistro-engine
kind: spec
status: Proposed
created: 2026-12-19
history:
  - status: Proposed
    date: 2026-12-19
    reason: "Provider independence design review for initiative #3114"
substrate: ["maistro-engine#ADR-104","maistro-engine#ADR-100526-9c55"]
implements: ["maistro-engine#ADR-121926-e6f9"]
related: []
supersedes: []
blocks: []
blocked-by: []
contracts: [boundary]
tests:
  - tests/test_provider_operation_profile.py
layer: Tools
owners: []
---

# SPEC-121926-f3cf | Validate and execute data only operation packages

## Contract

The cited tests cover descriptor shape only. Host behavior remains proposed.

The first profile accepts the [read operation schema](../architecture/provider-independence/read-operation.schema.json). Install through the signed extension artifact contract. Strictly parse, validate and normalize before activation. Derive authority from the host and apply the intersection of package, operator, Workspace and agent permissions. Compile a typed operation to a registered provider call. The schema is structural. Host policy must additionally validate the destination, resolved inputs, response limits and trust.

## Acceptance criteria

- [ ] **AC-1** Install an independent fixture with no core changes. Equivalent JSON and constrained YAML produce the same normalized data. A duplicate key, unsupported contract, unsigned artifact, conflicting operation ID or disallowed scope blocks registration.

- [ ] **AC-2** Reject unapproved origins, arbitrary transport headers, secret fields, unsafe path segments and requests beyond the page or byte budget. Encoding must treat a dynamic segment as one segment. Revalidate any address change.

- [ ] **AC-3** List operations from chat, graph editing and a widget under two principals. Hidden or revoked operations are unavailable even to a caller using a stale catalog.

- [ ] **AC-4** Record one Invocation for a physical read. Apply timeout and cancellation. Missing data pointer, malformed response, transport failure and access denial produce distinct outcomes. Never log an injected secret sentinel.

## Verification

<!-- ac-state: unproven AC-1 - pending authorized host installation and invocation tests beyond schema checks (#3129) -->
<!-- ac-state: unproven AC-2 - pending authorized host installation and invocation tests beyond schema checks (#3129) -->
<!-- ac-state: unproven AC-3 - pending authorized host installation and invocation tests beyond schema checks (#3129) -->
<!-- ac-state: unproven AC-4 - pending authorized host installation and invocation tests beyond schema checks (#3129) -->

Exercise the actual supported entrypoint under [#3117](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3117). Record the source revision, package versions, actual backend, fixture identities, observed outcomes, executed and skipped scenarios and any residual unsupported path. These are proposed tests. No execution credit is claimed by this specification.

| Work item | Implementation boundary |
| --- | --- |
| [#3128](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3128) | Validate data-only tool descriptors in the existing extension host |
| [#3129](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3129) | Bind one generic HTTP operation through governed extension execution |
| [#3130](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3130) | Unify discovery for declarative operations, skills and executable adapters |

## Rollback and compatibility

Remove the candidate registration on any failed activation. Keep existing package types unchanged and route unsupported protocols to separately reviewed adapters.
