---
inventory-delta:
  tests/: +2
---
# #2724: successful scanner GETs must not consume an invitation

Adds two parametrized nodes to the existing shipped-ASGI production-vector
suite: repeated GETs to the view URL (200) and the POST-only settlement URL
(405), with the matching contact and CSRF headers. The existing anonymous
scanner test returns 400 before gateway resolution, so it cannot detect a GET
that accidentally consumes an invite after successful resolution.

Both nodes inspect the complete stored invite snapshot and the absence of
settlements after each GET. A subsequent explicit POST must succeed with the
same one-use credential, record exactly the submitted payload, and consume
exactly one use. This positive control rules out a permanently closed door.
The tests use the existing app, routes, gateway and reference-store fixture;
no new authority, production implementation, gate, or evidence ledger changes.

This is **local HTTP-method safety evidence**, not provider-backed scanning,
verified identity, a deployed lifecycle, or production certification. The
matching contact header remains self-asserted; the existing strict impersonation
xfails still expose that gap. PostgreSQL continuation, durability, signing,
Entra/Google, hosted CI and UAT requirements are unchanged.

Focused execution:

```bash
uv run pytest tests/test_external_interaction_production_vectors_2724.py -k scanner_get -q
```

An in-process mutation that calls `record_use` during successful `resolve`
produces two failures: the view case catches `uses: 1` instead of `0`, and the
method-refusal case's POST control catches premature exhaustion (404, not 201).
No production source is modified for this probe. A separate attempted route
registration mutation did not reach pytest (the app's direct route list did not
contain the settlement route); it supplies no mutation evidence. The actual
unmodified 405 response is executed evidence, not a claim that this second
mutation was validated.
