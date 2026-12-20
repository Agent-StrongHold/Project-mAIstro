# Attempt retrospective — lane L2982 (issue #2982, capability attenuation delegation)

## What I tried
- Repair round: resumed the branch mid-merge (prior attempt died at preflight on a gh API rate limit after starting `git merge eebe672ba4`). Preserved all salvage: staged develop-side content was intact; only `ATTEMPT-RETRO.md` conflicted (three lanes' retros). Resolved it in place and committed the merge — branch now contains develop `eebe672ba4` (the #2966 slice); nothing reset or cleaned.
- Re-validated the slice implementation from commit `f887bcb19f` against the retired slice ledger (`git show 574e7ddd04:docs/planning/epic-906-slices.md`, Slice 2 `capability_attenuation_delegation`, 4 ACs).
- Found and fixed a real gate failure: `check-vulture-baseline.py` (CI args) exited 1 — the new module's local name `escalated` collided with the still-dead property `capabilities/slots/self_repair.py::escalated`, so vulture's name-based scan masked that banked identity ("1 recorded identity no longer found — prune them"). Renamed the local to `escalated_actions` (`attenuation.py`); the truthful scan is restored, zero ledger edits.
- Re-derived provenance ledgers per AGENTS.md (`capture-baseline-provenance.py --mode capture`): reachability `_generated_from` 1693→1694 production modules (new `attenuation.py`); `unreachable` list unchanged (module is reachable); `--mode verify` now exits 0.
- Mutation probe: disabled the escalation check in `attenuation.py` → exactly the 5 escalation tests failed (5F/16P), restored via edit.

## What worked
- Implementation held up untouched except the variable rename: `sentinel/attenuation.py` (`AttenuatingDelegationAuthority` + `permission_table_caller_actions`), exports in `sentinel/__init__.py`, 21 tests, inventory note `docs/testing/inventory-notes/2982-capability-attenuation-delegation.md` (+21).
- Final battery all green: security+a2a `1921 passed, 26 skipped`; develop's merged `tests/test_m8_emerging_direction_dispositions.py` 15/15; `ruff check .` + `ruff format --check .` clean; canonical mypy 1286 files clean; `check-suite-inventory.py` ok (21 suites); vulture `1256 reviewed identities -> 1255+1 findings` exit 0; promotion-surface, ratchet-provenance, shipped-surface-truth, stale-baselines, reachability-dispositions, provenance verify all exit 0.
- `git diff origin/develop -- packages/maistro-core/src/maistro/security/sentinel/delegation.py` is empty — shipped types unchanged (wrapper, not a fork).

## What didn't
- No `check-*.log` files exist in the job directory — the verifier ran no deterministic checks (rate-limited preflight); all validation here was re-run by hand.
- First rename draft had ruff-unfriendly string-concat formatting; caught by `ruff format --check` and fixed.

## What might work next
- Reviewer: re-run `uv run pytest packages/maistro-core/tests/security/test_delegation_attenuation.py packages/maistro-core/tests/a2a/test_broker.py -q` (43 passed) and confirm the delegation.py diff vs develop is empty.
- If a GRADUATE decision is taken, wire `AttenuatingDelegationAuthority` around `_wire_delegation_authority` in `container.py` (one-line wrap) and route through the Sentinel/ADR-068 owners; production wiring is intentionally NOT in this slice (INCUBATE disposition per the epic contract).
