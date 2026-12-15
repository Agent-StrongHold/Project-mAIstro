---
inventory-delta:
  packages/hive-conductor/backend/tests: +5
---

# attention-wait-ages

## What moved

`packages/hive-conductor/backend/tests/test_attention_projection.py`, five new
tests (+5 node IDs, no parametrization):

- `test_a_pause_carries_its_own_paused_at_and_deadline`
- `test_a_pause_without_paused_at_reports_no_age_rather_than_inventing_one`
- `test_each_source_names_the_field_its_wait_started_from`
- `test_a_discovery_shows_its_expiry_without_reranking`
- `test_a_stack_waits_since_its_earliest_member_pause`

and the same file's helper `_paused_record` gained an optional `paused_at`.

## Why

Decide rows show a wait age and a due time. The Attention projection now
returns `waiting_since` / `waiting_since_field` and `deadline` /
`deadline_field` on every item, copied verbatim from the owning source
(pause `paused_at`, failed Run `finished_at`, message/proposal `created_at`,
pack request `requested_at`, discovery `surfaced_at` / `expires_at`, stacked
decisions from their earliest member pause). Absent source fields stay `None`.
