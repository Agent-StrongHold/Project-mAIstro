---
inventory-delta:
  packages/maistro-core/tests: +5
  packages/maistro-server/tests: +6
---

# System worker charters and operator pause (#3381)

`packages/maistro-core/tests/system_workers/test_charter_and_control.py` adds
five tests: a worker refuses an operation outside its list, a pause raises an
alert that a second reader sees and a resume clears, a pause requires a reason
while leaving the other workers running, pause replay ignores foreign events
and pages past the first stream page, and an event with no sequence does not
pause a worker.

`packages/maistro-server/tests/api/test_system_workers.py` adds six tests: an
admin pause returns the alert and stops the Events cadence, a non-admin is
refused, an unknown worker is not found, a paused Events worker does not call
`process_durable_events`, a paused Recovery worker does not call
`recover_abandoned_attempts`, and the routes refuse missing auth, a blank
reason, and an unconfigured control.

No tests were removed and no skips were added.
