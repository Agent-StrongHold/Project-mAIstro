---
inventory-delta:
  packages/hive-conductor/backend/tests: +21
---
# 3098-research-focus

Added `packages/hive-conductor/backend/tests/test_research_focus.py` (+21
tests, 0 removed) covering issue #3098 AC1-AC3 on the real layout service,
route and chat tool:

- AC1: `compare_runs` resolves to a compatible chart carrying exactly the
  Run ids (closed typed config, bound to the first Run); `plan_next_trial`
  opens the planner; no compatible hosted widget (today's registry, or
  everything compatible dismissed) falls back to the existing chat with
  `retain_session`/`retain_draft`, writing nothing. Compatibility is derived
  from the module registry (binds `run` + declares the capability's config
  key as an array), never listed by module id.
- AC2: Focus places through `home_layouts.place_adaptive_scope` as a
  temporary adaptive panel; locked/fixed panels are refused (403), a dirty
  panel is never displaced (409 `dirty_region_conflict`), a full rail
  answers 409 `adaptive_slots_full` with the switch choices, and an explicit
  `replace_region_id` switches an unlocked, unedited panel while the locked
  and edited ones survive. User lock blocks the Agent and undo; dismissal
  stops the suggestion.
- AC3: `apply_focus` never reaches the engine (monkeypatched to raise),
  the intent is `extra="forbid"` (no scope/pin/slot field), the row lands
  only in the caller's scope, an unavailable widget is refused by the layout
  service, and the chat tool refuses without a turn binding or view and
  ignores aimed arguments. Route authorization is fail closed (401/404/403,
  unknown view recovery, 422 for unanswerable intents); tool and route land
  in the same durable row; `research_focus` is a mutating effect at the
  dispatch gate.
