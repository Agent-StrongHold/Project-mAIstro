---
inventory-delta:
  tests/: +3
---

# #465 — shipped-surface truth reconciliation: timer-detector regression tests

## What moved

`tests/test_shipped_surface_truth.py` gains three tests pinning the
`_TIMER_CALLBACK_RE` fix that retired the RSI.tsx `timer-status-simulation`
false positive:

- `test_rearm_backoff_timer_with_dynamic_delay_is_not_a_simulation` — the
  #359 resilient-poll re-arm shape (`setTimeout(() => void run(false),
  backoffDelayMs())` followed by backend-status-rendering JSX) fires no
  timer signal. Before the fix, the lazy DOTALL body could not satisfy its
  numeric-delay lookahead at the timer's own argument list, so it swallowed
  hundreds of unrelated later lines and misattributed their status words to
  the timer.
- `test_timer_with_dynamic_delay_and_success_callback_is_still_flagged` — a
  success-status callback stays a client-side simulation whatever computes
  the delay; previously this shape was flagged only accidentally.
- `test_timer_callback_with_status_argument_is_still_flagged` — a status word
  in the callback's own arguments (multi-argument callback) is still caught,
  which is why the capture backtracks from the full statement rather than
  stopping at the first comma.

## Why these and nothing else

The five hive-conductor backend rows (`build_container`, `discover_tools`,
`scan_server`, `contradict_entry`, `reload_settings`, plus the adjacent
`suggest_dockerfile`) are dispositioned from already-pinned tests
(test_containers_routes.py, test_mcp_routes.py, test_memory_routes.py,
test_noop_route_contracts.py — 140 tests, all green under the disposable-PG
harness); no new backend tests were needed because each surface's truthful
behavior already has a pinning test, and the matrix rows now cite it.
