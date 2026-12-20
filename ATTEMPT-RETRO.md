# Attempt retrospective — lane L2982 (issue #2982, capability attenuation delegation)

## What I tried
- Repair round: resumed the branch mid-merge (prior attempt died at preflight on a gh API rate limit after starting `git merge eebe672ba4`). Preserved all salvage: staged develop-side content was intact; only `ATTEMPT-RETRO.md` conflicted (three lanes' retros). Resolved it with this file and completed the merge, so the branch now contains develop `eebe672ba4` (the #2966 slice) — conflict resolved in place, nothing reset or cleaned.
- Re-validated the existing slice implementation from commit `f887bcb19f` against the retired slice ledger (`git show 574e7ddd04:docs/planning/epic-906-slices.md`, Slice 2 `capability_attenuation_delegation`, 4 ACs): wrapper-not-fork, negative escalation-refusal tests, legitimate-delegation survival, no second authorization path.
- Validation battery: targeted pytest (attenuation suite + `test_broker.py`), full `packages/maistro-core/tests/security` + `tests/a2a` suites, ruff check/format, canonical mypy, `check-suite-inventory.py`, `check-doc-links.py`, `check-backlog-consistency.py`, and develop's new `tests/test_m8_emerging_direction_dispositions.py` post-merge.
- Mutation probe: disabled the escalation check in `attenuation.py` and confirmed exactly the escalation tests fail (then restored).

## What worked
- Implementation from prior attempts held up: `packages/maistro-core/src/maistro/security/sentinel/attenuation.py` (`AttenuatingDelegationAuthority` + `permission_table_caller_actions`), exports in `sentinel/__init__.py`, 21 tests, inventory note `docs/testing/inventory-notes/2982-capability-attenuation-delegation.md` (+21).
- `git diff eebe672ba4...HEAD -- packages/maistro-core/src/maistro/security/sentinel/delegation.py` is empty — shipped `DelegationAuthority`/`DelegationGrant`/`DelegationRequest` types untouched (wrapper, not a fork; no second authorization path).
- Merge `eebe672ba4` completed cleanly except the retro file; develop's #2966 content (docs/research dispositions, `tests/test_m8_emerging_direction_dispositions.py` + its inventory note) merged intact.

## What didn't
- No `check-*.log` files exist in the job directory (verifier ran no deterministic checks; recorded, not guessed).
- `check-suite-inventory.py` exits 1 locally on 6 pre-existing environment-gated collection errors (`extensions/reference-*`, `maistro-ext-harness`) — present on develop too, not caused by this diff; `packages/maistro-core/tests` row passes with the +21 delta aggregated.

## What might work next
- Reviewer: re-run `uv run pytest packages/maistro-core/tests/security/test_delegation_attenuation.py packages/maistro-core/tests/a2a/test_broker.py -q` and confirm `git diff origin/develop -- packages/maistro-core/src/maistro/security/sentinel/delegation.py` is empty.
- If a GRADUATE decision is taken, wire `AttenuatingDelegationAuthority` around `_wire_delegation_authority` in `container.py` (one-line wrap) and route through the Sentinel/ADR-068 owners; production wiring is intentionally NOT in this slice (INCUBATE disposition, per the epic contract).
