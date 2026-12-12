## What I tried

- Created `decision_stream.py` in `packages/maistro-core/src/maistro/fleet_comms/` implementing a DecisionStreamRegistry that tracks one shared decision record per (kind, subject, revision) key across all surfaces
- Updated `fleet_comms/__init__.py` to export the new decision stream module (DecisionStreamId, DecisionRecord, DecisionStreamRegistry, get_decision_registry, record_decision)
- Implemented core policies: first-decision-wins idempotency, rejection reason feedback, revision-bound approvals, and audit event recording
- Verified all 68 fleet_comms tests pass and the full test suite (19397 tests) remains green

## What worked

- The decision stream registry correctly shares one decision record across multiple surfaces for the same (kind, subject, revision)
- Rejection reasons are stored and retrievable via `get_rejection_reason()` for the model's next turn
- `invalidate_approval_by_revision()` correctly updates the approved_revision when the artifact changes
- Audit events are recorded with `audit_event_id` on each DecisionRecord
- All existing tests pass without modification
- Ruff linting and formatting pass

## What didn't

- Initial implementation had the key including `lane`, which prevented surface-sharing; fixed by using `(kind, subject, revision)` as the dedupe key
- Initial `get_rejection_reason()` and similar lookup methods used wrong key format; fixed by updating methods to use `(kind, subject, revision)`

## What might work next

- Integrate the decision stream with the graph execution nodes (human_fence, etc.) to record decisions during HITL pauses
- Add UI accessibility improvements for worksurface decision paths (keyboard/screen-reader)
- Create specific tests for the decision stream acceptance criteria
- Extend the attention projection to surface decision records
