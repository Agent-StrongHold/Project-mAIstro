# Attempt retro — lane L2828, repair of #2828 (PR #2835) at b890aa0156

## What I tried
- Verified the prior implementation (`fleet_comms/decision_stream.py`) against the issue's acceptance criteria; found it had **no tests at all** and four real defects: revision-change "invalidation" re-approved the new revision (backwards), `_write_audit_event` was a literal `pass`, `get_decision_or_already_decided` minted fake records with empty lane/revision on a miss, and `_audit_id` was dead.
- Rewrote `decision_stream.py`: first-wins idempotency with an explicit `DecisionResult(record, already_decided)` echo; rejection reason retrievable; approval bound to `approved_revision` and invalidated (stamped, not rewritten) when a new decision arrives at a new revision; real queryable `DecisionAuditEvent` trail (`decision_recorded` + `approval_invalidated`); decisions land on the same `AttentionLedger` (one inbox).
- Wired the stream as a `FleetComms` channel (`decide`, `corrective_result`, `decision_audit`) and added matching ops to `fleet_comms/cli.py` — the package's stated production entry point — so every new identity is reachable from real code, which is what made the vulture gate pass with **zero** new findings instead of requiring an unauthorized ledger grant (base has no vulture entries for this module; the two-merges rule forbids self-authorization).
- Added 11 tests (`test_decision_stream.py` +8, `test_cli.py` +3), facade pins in `test_public_surface.py`, inventory note `docs/testing/inventory-notes/2828-decision-stream.md` (+11), and listed the new file in SPEC-286's `tests:`.
- Ran the CI battery: ruff check/format, `check-vulture-baseline.py` (CI args), reachability + dispositions, contract-markers, shell-execution, suite-inventory, ac-state, promotion-surface, backlog-consistency, `mypy --strict` on fleet_comms, full maistro-core pytest.

## What worked
- The wiring-first approach to vulture: gate went 1196→1198 findings→ back to 1196→1196 exactly. `check-vulture-baseline.py packages/*/src --min-confidence 60 --exclude '*/third_party/*'` exits 0.
- Full suite: 19433 passed, 1409 skipped, 9 xfailed (16:14). All gates exit 0.
- `vulture` counts attribute reads across the scanned tree, so the CLI op handlers cleared the facade methods; dataclass fields needed genuine reads (`approval_applies` now checks `record.approved_revision == revision`; the audit trail renders `decision_id`).

## What didn't
- Banking the 6 unbanked identities in `quality/vulture-baseline.json` was **not** an option: `load_authorizations` reads grants from the merge base (5eb655390f), which has none for this module — the two-merges rule blocks self-authorization. That is why the fix had to be code, not ledger.
- `cli.run_envelope` returns only the digest, so echo assertions had to go through `cli._apply` (3 test rewrites).
- The attention ledger dedupes ask+decision into one entry (occurrences=2) — first assertion draft expected two entries.

## What might work next
- Rejection-reason feedback still has no consumer in the graph execution loop (HITL answer path / fence nodes): the corrective tool result is produced at the FleetComms/CLI boundary but no lane turn-composer reads it yet. Wiring it at `submit_hitl_answer`/fence seams is the remaining criterion-2 depth.
- Keyboard/screen-reader criterion is unverifiable here: no worksurface UI exists anywhere in-repo (grep over packages/ found only the module's own docstring).
- The in-memory registry is not durable; a store-backed registry should follow the ApprovalStore pattern before any product adoption.

## Residual risks
- `mypy --strict packages/maistro-core/src` has 1 pre-existing error (`cli/_install.py`: `maistro_bootstrap.cli` import-not-found; missing optional extra in this venv) — identical with changes stashed, not mine.
- Two-surface evidence is registry/FleetComms/CLI-level, not an end-to-end LLM turn.
