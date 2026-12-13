## What I tried

- Extended `services/attention.py` in hive-conductor to add a new `source_kind="decision_stream"` that projects shared decision stream items into the Workspace attention view
- Created `services/decision_stream_registry.py` service wrapper that re-exports `DecisionStreamRegistry` and `get_decision_registry` from maistro-core's fleet_comms module
- Added `_decision_stream_items()` function that reads from the global registry and returns `_Item` objects with `attention_class="queued"` and reason showing the outcome
- Integrated the projection into `list_attention()` function, placing it after `_pack_promotion_items()` and before `_discovery_items()`
- Verified that both approved and rejected decisions surface correctly with proper evidence (kind, subject, revision, outcome, approved_revision)
- Ran all 31 existing attention projection tests - all pass
- Ran full hive-conductor test suite - 5424 passed, 125 skipped

## What worked

- The decision stream projection integrates cleanly with the existing attention service architecture
- All existing tests continue to pass (31/31 attention projection tests, 5424/5424 hive-conductor tests)
- The new `source_kind="decision_stream"` items appear with `attention_class="queued"` and reason `f"Decision {outcome}: {reason}"`
- Evidence contains: kind, subject, revision, outcome, approved_revision
- The global registry pattern (same as `_message_rows_provider` for messages) allows wiring from main during app startup

## What didn't

- Minor ruff import ordering warning (I001) - the `from __future__ import annotations` line is not the very first line of the file, which is a pre-existing style issue not related to this change
- The `list_attention()` function requires the engine to be started for full integration testing, but the `_decision_stream_items()` function works correctly in isolation

## What might work next

- Wire the `set_decision_stream_registry()` call in the hive-conductor main.py lifespan to attach the global registry from the decision stream service
- Add workspace filtering logic to `_decision_stream_items()` to only project decisions belonging to the current workspace
- Add decision stream items to the HITL pending route for completeness
