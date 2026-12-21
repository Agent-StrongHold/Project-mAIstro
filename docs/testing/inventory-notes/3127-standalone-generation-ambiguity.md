---
inventory-delta:
  packages/maistro-canvas/tests: 0
---
# Standalone Canvas generation ambiguity (#3127, partial)

Vitest inventory: +17 (not a pytest inventory recipe; pytest delta is zero).

Seventeen Vitest cases execute the real `frontend/server.js` Express entrypoint
in a child process with a recording HTTP provider: four image configurations
(Azure and gateway image, pipeline-image, image-edit) times three ambiguous
failures (socket disconnect, timeout before headers, timeout during body), plus
five successful requests (including chat) with token rejection before network.
All provider credentials are synthetic; possible Gemini fallback is redirected
to the recorder. Existing child deadlines are shortened for deterministic fault
injection; assertions concern request counts and responses, not elapsed time.

This is NOT effect-convergence completion. Token rejection is not Binding scope
admission; success responses do not establish correlated Invocation evidence.
The legacy launcher still resolves vendor secrets and performs direct HTTP.
No launcher or consumer is removed. Accepted ADR-105 and ADR-081226-6b46 require
canonical model/effect ownership; this bounded safety stop introduces no new
authorization, scheduler, event store or execution authority.
