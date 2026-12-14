---
inventory-delta:
  tests/: +5
---
# #2724: refused submissions cannot consume an invitation

Adds five parametrized cases to the existing shipped-ASGI vector suite:
missing CSRF, missing identity, wrong identity, malformed data, and attempted
interaction retargeting. Existing negative cases assert HTTP refusal codes;
these cases additionally require the **complete stored invite** to remain
unchanged and the settlement list to stay empty after repeated refusals.

The same one-use credential must then accept exactly one valid response,
record exactly the recipient's payload against the assigned interaction,
and refuse replay without modifying the consumed invite or settlement.
This catches a refused request that burns a use or records an answer while
still returning the expected error code. No new production authority or
fixture implementation is introduced.

These are local HTTP refusal/state-safety checks through the existing app,
routes, gateway and reference store. They do not prove verified identity,
exact-payload signing, rendered content safety, real-PG HTTP lifecycle,
provider verification, deployed email, CI or UAT. Existing production
requirement probes and the certification hold remain in force.

Focused command:

```bash
uv run pytest tests/test_external_interaction_production_vectors_2724.py -k refused_submission -x -q
```

Result: **5 passed**. A separate in-process transport-boundary mutation calls
`record_use` after each real HTTP refusal, preserving the expected status code.
All five cases fail at the invite-snapshot comparison (`uses: 1` versus `0`).
The mutation is fault injection, not evidence of a currently shipped write on
refusal; no production source was modified. Script and output are retained in
job `d9895ad051b44acf9684a1ac66e83f23/validation/`.

Four-file certification/regression pack: **321 passed / 4 xfailed**. Existing
requirement probes under `--runxfail`: **4 failed / 29 passed**, still exposing
copied-contact impersonation, reference-store reconstruction loss and the
suspending-store race. Strict certification gate exits **1**. Ruff, formatting
and the 21-suite inventory check pass (`tests/: +5`). No quality ledger,
certification evidence claim or production code changed.
