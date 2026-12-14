---
inventory-delta:
  tests/: +1
---
# #2724: reproduce outstanding invite loss on store reconstruction

Adds one strict expected-failure node in
`tests/test_external_interaction_production_vectors_2724.py`:
`TestInviteReconstructionBoundary::test_restart_store_reconstruction_preserves_outstanding_invite`.

The HTTP probe first proves the original invite resolves, replaces the gateway
with the same fresh reference-store composition used by server startup, proves
a new invite resolves, then requires the outstanding original invite to survive.
Only the observed uniform 404 after successful controls raises the specific
`_OutstandingInviteLost` expected failure. Unrelated errors and broken controls
fail normally. Fixture teardown clears the process-global configured gateway.

This is an isolated reconstruction probe, **not** a real server restart,
PostgreSQL test, or evidence of canonical graph continuation. The fixture pins
the current reference composition; it must be replaced alongside future durable
startup wiring. The restart vector stays blocked and is not added to
`COVERED_VECTORS`; no certification gate or claim changes. Accepted
ADR-082826-d9f5 and ADR-083026-6c72 require canonical state/settlement authority;
this test adds no store implementation, scheduler, identity or settlement path.

Reproduce the known loss with:

```bash
uv run pytest tests/test_external_interaction_production_vectors_2724.py::TestInviteReconstructionBoundary --runxfail -q
```

Expected on this composition: one failure identifying original-invite 404 after
fresh-invite 200. Normal execution records one xfail, not a passing restart test.
Also corrects the stale blocked-path rationale: A9 management exists at the
assigned base; identity wiring and process-local invites still prevent E2E proof.
