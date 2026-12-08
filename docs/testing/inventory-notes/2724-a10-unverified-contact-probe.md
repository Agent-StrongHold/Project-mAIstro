---
inventory-delta:
  tests/: +2
---
# #2724: make the forwarded-token impersonation blocker reproducible

Adds two parametrized nodes in
`tests/test_external_interaction_production_vectors_2724.py`, exercising reveal
and settlement through the shipped `maistro_server.main.app`. The previous
forwarded-link test supplied the attacker's *own* contact header. These cases
copy the intended recipient's contact instead, with no OIDC exchange, member
session or signing evidence. That difference reproduces the actual A2/A6
composition gap previously recorded only by a job-local probe.

Both cases are **strict expected failures**, not passing security evidence.
Only `_UnverifiedContactAccepted` (the observed 200/201 bypass) is expected;
setup errors, broken forged-token controls, unrelated HTTP errors and writes
on refused requests fail normally. Once the door refuses this attack, strict
XPASS requires removing the annotation and validating the real identity flow.
Neither node is added to `COVERED_VECTORS`; no certification claim or gate is
changed. The reference in-memory gateway cannot prove production durability.

Reproduce the underlying failures explicitly:

```bash
uv run pytest tests/test_external_interaction_production_vectors_2724.py -k impersonate --runxfail -q
```

Expected on the current shipped composition: two failures, revealing HTTP 200
and settlement HTTP 201 respectively. Normal execution records two xfails, not
two successful negative tests. This test-only increment replaces repeated
out-of-tree probes; implementing missing identity or workspace authority in A10
would exceed epic slice 7's certification-only scope.
