---
inventory-delta:
  packages/maistro-server/tests: -3
---
# 3353-chat-error-logs

Removed the three `_extract_user_message` tests. Chat error logs no longer
read the user message, and the remaining log contract asserts the message
text is absent.
