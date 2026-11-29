# Issue #1867: decision inputs and implementation gate (2026-11-29)

## Disposition

**Blocked: no accepted owner decision authorizing an Evolution background actor or defining its runtime contract was found in the supplied issue snapshot or accepted ADRs inspected.** This note records the implementation boundary; it does not select an actor, grant authority, or claim acceptance. No runtime or authorization behavior is changed by this change.

ADR-088 is accepted, but labels Evolve experimental and defines domain-cycle recovery around the canonical Run lifecycle; it does not define unattended cadence authority, actor provenance, cadence readiness, or manual/status semantics. Its listed Evolve owner is not an approval of a new background authority contract. ADR-068 requires action authority to be grounded in the principal and scope; it does not authorize repurposing a service identity as Evolution authority.

## Current production evidence

- `packages/hive-conductor/backend/services/evolution.py:413-448` derives execution availability from canonical execution ownership and initialized/restored domain state. It has no background-actor authority check.
- `packages/hive-conductor/backend/services/evolution.py:764-780` starts cadence when that availability is true and loops while availability remains true.
- `packages/hive-conductor/backend/services/evolution.py:799-860` permits the cycle actor to be absent (`None`) and forwards it into canonical admission. This is not a basis for inventing or injecting an actor.
- `packages/hive-conductor/backend/services/evolution.py:928-938` exposes a single execution availability/status view; it does not separately report manual request readiness and unattended cadence readiness.
- The existing cadence tests in `packages/hive-conductor/backend/tests/test_evolution_recovery_cadence.py` exercise recovery cadence, not Evolution actor readiness or the decision-table cases below.

These source observations are not a claim of a new deployment/PostgreSQL/security test pass. The prior local reproduction recorded in issue #1867 is historical evidence and should not be relabeled as current validation.

## Decision table required before implementation

| Engine/domain | Manual request actor | Background authority | Required decision before behavior can be implemented |
|---|---|---|---|
| unavailable | present or absent | any | API/status/control must report execution unavailable; distinguish domain initialization failure (#1331) from authority refusal |
| available | present and valid | absent | decide whether manual canonical Run is available independently while cadence remains disabled |
| available | absent | absent | no manual admission; no cadence admission; status must not claim executable unattended cadence |
| available | any | present, valid, and in scope | owner must define source, configuring owner, authentication/delegation provenance, exact Workspace/Project scope, revocation, and accepted profile/release |
| available | any | invalid, foreign-scope, or revoked | canonical admission must fail closed; define honest pre-tick and post-refusal status without repeated guaranteed-impossible admissions |
| available | valid | a canonical Run was admitted and later fails | represent this as an admitted Run failure, not as pre-admission unavailability |

No cells above are a product decision; they enumerate required coverage only.

## Prospective real-path validation plan

After an owner-approved contract is linked, add tests through the real Evolution cadence/status/manual route and canonical admission paths. Verify: absent authority creates no Run; valid authority creates a correctly scoped canonical Run with actor and executor provenance; invalid/foreign/revoked authority is rejected without a Run and leaves honest post-tick status; a valid manual actor remains usable if the selected contract permits manual-only operation; engine/domain unavailable remains distinct; and an admitted Run that later fails remains represented as a Run failure. Tests must not use actor-injecting autouse fixtures, bypass canonical admission, invent principals, or treat the task-service identity as proof of background authorization. Update the test inventory note for any test added.

## Re-verification (2026-11-29, second round, worktree auto-1867 @ 86c781e8)

Independent re-check of the blocked disposition, executed against the tree and a fresh GitHub snapshot captured 2026-11-29T22:07Z plus a live `git fetch origin`:

- Issue-thread census: all 502 comments on #1867 are `maistro-progress` bot notices from a single account; no comment by any other author, and no accepted owner decision, exists in the thread.
- Upstream movement: `origin/develop` still resolves to the develop base `a231d3c08aa393c79f0d3fe0db7d58bae11335c7` (fetch performed this round); no new ADR, spec, or decision commit landed. Open PRs on develop include none that carries an Evolution background-actor contract (the ADR/spec registry has no accepted ADR defining unattended Evolution authority).
- ADR re-read at this tree: `docs/adr/ADR-088-maistro-evolve-experimental.md` is `status: Accepted` but self-describes maistro-evolve as EXPERIMENTAL with no stability contract and "a direction record, not a contract"; it contains no cadence, actor, or unattended-authority text. `docs/adr/ADR-068-unified-authorization-and-elevation.md` grounds every action in a principal and scope and gives agents only a subset of an owning human's authority; it defines no Evolution background principal. No other accepted ADR answers the issue's six deliverables.
- Source citations above re-verified at this tree: `_refresh_execution_availability` (evolution.py:413-448), `run_loop` cadence gate (764-780), actor-optional cycle entry forwarding `actor_principal_id` into canonical admission (799-860, forward at 859), and the single combined availability/status view (926-945) all match the described behavior.
- Focused validation executed this round (uv, hive-conductor backend): `tests/test_evolution_recovery_cadence.py` 6 passed; adjacent set `test_evolution_recovery.py + test_evolution_service.py` 53 passed; full local Evolution set (cadence, recovery, service, canonical edge cases, canonical graph, startup wiring, restart replay) 132 passed / 13 skipped. Note: an earlier round recorded "74 passed" for the cadence file; that figure does not reproduce (6 measured) and the counts above supersede it. `scripts/check-doc-links.py`: 0 broken links; `ruff check packages/hive-conductor/backend`: clean.
- Disposition unchanged: the gate stays closed. This note still records no decision; it only refreshes the evidence that none exists yet.

## Gate and next action

Follow-on implementation remains explicitly blocked until the accountable owner links an accepted ADR/spec or explicit contract disposition covering the issue's six decision deliverables. The decision must name the implementation owner and bounded follow-on scope. Do not reopen #1066's missing-Container defect, fold in #1331's failed domain-initialization class, alter release scope, or enable unattended execution in this decision-gated change.
