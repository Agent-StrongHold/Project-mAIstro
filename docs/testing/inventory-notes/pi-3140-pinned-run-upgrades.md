---
inventory-delta:
  packages/maistro-core/tests: +26
  packages/maistro-server/tests: +3
---
# Pinned-Run upgrades, rollback and emergency revocation (#3140)

`packages/maistro-core/tests/extensions/test_pinned_run_upgrades.py` (26 cases)
drives the governed lifecycle owner (`ExtensionInstallService`) through the
issue's acceptance sequence on reachable production behavior: preview the
permission and schema deltas of a candidate against the active version (5);
stage a broader v2 per Workspace, refuse activation without authorization, and
keep v1 serving after a failed activation (3); bind a Run's admission to v1,
activate v2, and resolve the paused Run back to exactly v1 — same derived
binding id, same verified digest, across a restart over the same store (6);
revoke the version a Run is pinned to and reject the stale handle, override
the operator pin, refuse rollback to a revoked version, and still uninstall
through the janitor afterwards (6); roll back to a known compatible version
while the revoked one is skipped (3); and refuse uninstall with every saved
and active dependent named exactly — only live records whose declared range
the version satisfies, never a released or voided Run (3).

`test_lifecycle_proof.py` keeps its 22 node ids; its end-state assertion moved
from "an ACTIVE record remains" to "the authorized records remain queryable
in REMOVED and nothing is left ACTIVE", because the proof now retires the
greeter so the notary it requires can be uninstalled. The proof script gained
two checks (62 → 64), and `docs/extensions/lifecycle-proof.md` quotes the new
count.

`packages/maistro-server/tests/api/test_extensions_api.py` (+3) covers the
`POST /installations/{id}/revoke` route over the real router, the `409` an
uninstall answers with the exact dependents, and the `POST /upgrade-preview`
route. No test is skipped.
