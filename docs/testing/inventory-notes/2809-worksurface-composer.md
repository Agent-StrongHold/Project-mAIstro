---
inventory-delta:
  packages/hive-conductor/backend/tests: +7
---
# 2809-worksurface-composer

Added `packages/hive-conductor/backend/tests/test_worksurface_composer.py` (+7
tests, 0 removed) covering issue #2809 AC1-AC4:

- Fail-closed authorization on `adaptive/place`, `adaptive/undo`, and
  `GET /v1/chat/turns/{turn_id}` (anonymous 401, non-member 404, foreign
  project 404, viewer 403).
- Module registry validation (unregistered module 422, arbitrary config keys
  422) and governed `adaptive/place` routed through `#2806`'s
  `compose_adaptive_scope` (prefer matching open panel, empty slot allocation,
  Lock/fixed-panel 403 protection, dirty-editor 409 protection, explicit 409
  `Replace / New view / Cancel` choices without silent eviction, stale revision
  409, and idempotency replay).
- Surgical `adaptive/undo` restoring previous unlocked slot without touching
  external work, refusing 403 after Lock (`pinned=True`), and refusing 409
  after user reconfiguration or prior undo.
- Server-verified worksurface context binding on `/v1/chat/stream`, dropping
  unauthorized hints, scanning `worksurface_context` through Warden (malicious
  content refusal), single-Run disambiguation for ambiguous multi-selection,
  retry deduplication by `turn_id`, and `GET /v1/chat/turns/{turn_id}` status
  refresh.
