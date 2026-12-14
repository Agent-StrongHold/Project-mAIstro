---
inventory-delta:
  packages/hive-conductor/backend/tests: +4
---

# #2866 — malformed pattern content over HTTP

Three parametrized cases exercise the actual authenticated import route with
an unsupported schema version, an unreviewed document field, and a malformed
identity. Each must answer 422 without changing the layout or filing an import
record. Unlike the pre-existing request-envelope tests, these reach the
service's Pydantic document validation.

Before the repair, TestClient raises an unhandled Pydantic ValidationError
instead of receiving the documented 422. The repair handles that error at the
HTTP boundary; it does not alter the module registry or execution authority.

One additional test imports the same pattern into two Workspaces and verifies
that each owns a distinct canonical template, is discoverable in its own
Workspace catalog, and exports the same pattern bytes. Before repair it fails
with `AssertionError: assert 'test.studio.graph' != 'test.studio.graph'`:
template hashes exclude workspace identity, so the second import reused the
first Workspace's row. IDs now include Workspace identity and export verifies
template ownership. Existing import records retain their recorded IDs; a
legacy cross-Workspace reference is refused as drift instead of endorsed.
