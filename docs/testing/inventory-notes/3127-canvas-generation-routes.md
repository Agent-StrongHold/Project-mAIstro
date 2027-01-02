---
inventory-delta:
  packages/maistro-server/tests: +4
---
# Canvas generation route acceptance (#3127)

Four server cases drive `POST /v2/canvas/chat` and `POST /v2/canvas/image`
against a recording gateway: a foreign Workspace and a non-member are refused
before any provider call, a successful call returns the Invocation filed on
that Run, and a provider timeout fails once without a second generation.

The Canvas launcher timeout cases are Vitest, so they do not change this
pytest inventory.
