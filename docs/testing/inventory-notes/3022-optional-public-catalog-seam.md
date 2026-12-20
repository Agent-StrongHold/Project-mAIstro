---
inventory-delta:
  packages/maistro-core/tests: +30
  packages/maistro-server/tests: +1
---
# 3022-optional-public-catalog-seam (+31)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Issue #3022 (slice `public-catalog-support` of epic #939) adds the optional
public/curated catalog seam: one curated public snapshot in the same signed,
snapshot-digested `catalog.json` format, served read-only to organizations
that opt in through `OrgExtensionPolicy.public_catalog_opt_in` (the audited
organization policy layer behind `PUT/GET /policy/orgs/{org_id}`), with a
durable SQLite catalog store so published snapshots — private and public —
survive restart.

The +31 collected node IDs:

- `packages/maistro-core/tests/extensions/test_public_catalog_seam.py` (+26):
  one parametrized suite over both store implementations (in-memory and the
  SQLite twin, mirroring the install-store conformance posture). Covers each
  acceptance criterion: opted-in discovery with digest/snapshot provenance and
  the private-seed-wins merge rule; tamper refusal (digest mismatch, and a
  spliced attacker-signed entry refused against the curated publishing key)
  with the digest check proven to gate manifest inspection; non-opted-in orgs
  seeing nothing across list/versions/detail with locks unable to gain public
  provenance; opt-in as audited, queryable policy state with no second trust
  input (the org policy field set is pinned, and trust still fails closed);
  append-only publication history on the durable store; restart durability
  serving the identical digest-anchored entry set while a never-opted-in org
  still sees nothing; tampered durable rows failing closed at read; and
  fail-closed configuration (publishing without a public store raises). Four
  of the 26 are the in-memory leg's by-design skips of the two restart-only
  cases (the durable store owns restart and tamper-in-place).
- `packages/maistro-core/tests/extensions/test_container_wiring.py` (+4): the
  SQLite catalog twin is wired whenever the container owns a SQLite connection
  with one store object backing both seams; `memory://` stays in-memory; and
  per-org opt-in resolves from the organization policy layer (default
  fail-closed, follows an audited policy change, no cross-org leak).
- `packages/maistro-server/tests/api/test_extensions_policy_api.py` (+1): the
  opt-in flag round-trips through `PUT/GET /policy/orgs/{org_id}` with default
  False, and each flip lands an `org-policy-set` audit row naming the state.

One existing case was reconciled, not added:
`test_catalog_service.py::test_service_surface_offers_no_runtime_authority`
pins the exact `CatalogService` method surface, so the two new seam methods
(`publish_public_catalog`, `public_catalog`) and the `_effective_pairs`
internal join the pinned set — the no-install/activate assertion still holds.
