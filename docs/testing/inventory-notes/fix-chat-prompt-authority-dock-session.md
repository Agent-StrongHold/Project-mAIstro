---
inventory-delta:
  packages/hive-conductor/backend/tests: +36
---

# Chat server prompt authority, Warden parity, and dock session kind

Added `packages/hive-conductor/backend/tests/test_chat_server_prompt_authority.py`
(+36 collected node IDs) covering security fixes at the Conductor chat boundary:

- Server prompt authority: privileged or unknown caller roles (`system`,
  `developer`, mixed-case/padded variants, unknown roles) cannot replace the
  authoritative server `system` prompt and are demoted into delimited
  `<app_supplied_context>` user-role blocks placed before the conversation, with
  embedded delimiter tags defanged and empty/non-text blocks dropped.
- Warden parity: the security gate scans every assembled message the model
  receives, labels demoted client `system`/`developer` text as untrusted Warden
  context, and refuses split-payload injections across both `/v1/chat/complete`
  and `/v1/chat/stream`.
- No user turn, no Run: turns without a caller `user` message return HTTP 422
  before interview/admission/model execution across both surfaces and over HTTP.
- Dock session by `kind`: sessions carry a server-side `kind` (`chat` |
  `workspace_agent`) validated at creation; bounded one-time legacy adoption
  migrates pre-`kind` rows titled `"Workspace Agent"` or `"Workshop Agent"` once
  while refusing to adopt newly created `kind="chat"` rows; frontend dock adopts
  by `kind` rather than title.
- Prompt hygiene: structural guard ensuring `KnowledgeBase.tsx` does not
  hard-code a personal name into `MEMORY_SYSTEM`.

Existing tests in `test_chat_routes.py`, `test_chat_scan_forwarded_history.py`,
and `test_chat_voice_gates.py` were updated in place with zero net count change.
