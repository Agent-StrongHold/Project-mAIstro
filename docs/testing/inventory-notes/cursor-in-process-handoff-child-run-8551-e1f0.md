---
inventory-delta:
  formal/: -1
  packages/maistro-core/tests: -67
  packages/maistro-server/tests: +6
---

# In-installation agent handoff as a child Run (#3337)

- `packages/maistro-core/tests` (−71): the in-memory A2A task queue and its
  lifecycle suite are gone (`tests/a2a/test_lifecycle.py` deleted;
  `test_delegate.py` and `test_public_surface.py` rewritten around the
  capability registry). Delegate-remote tests now drive a queued `agent.run`
  child instead of an in-memory task. `test_in_process_handoff.py` adds the
  acceptance cases: child execution and parent resume, project fence, timeout,
  Goal reconciliation, and budget-owner correlation. Review follow-up adds
  four more cases: a failed target agent fails the child, a multi-node parent
  still finds its pause, settlement pages past unrelated parked Runs, and a
  transient resume error reparks the parent.
- `packages/maistro-server/tests` (+6): inbound `POST /a2a/tasks/create` is
  unavailable; the admitted-Run tick starts and stops with the server lifespan.
- `formal/` (−1): the TaskQueue/WorkerPool model is removed with the queue.
