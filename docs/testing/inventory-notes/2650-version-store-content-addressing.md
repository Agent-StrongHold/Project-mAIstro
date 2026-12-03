---
inventory-delta:
  packages/maistro-design/tests: +3
---
# Issue #2650 version-store content addressing

Issue #2650's premise ("append_version/get_version/versions are ellipsis
stubs, zero overrides") is stale at head 22a01826727e: the ellipsis bodies sit
in the `ArtifactVersionStore` **Protocol** (`version_store.py:196-202`), and
`PgArtifactVersionStore` — landed 2026-10-03 in PR #1664 — overrides all 14
protocol methods with zero ellipsis stubs (AST-verified this round). The
Postgres schema ships as `alembic/versions/049_design_artifact_versions.py`,
and `CreativeArtifactService` is the lock-checked write path over the store.
39 existing tests already drove the store against SQLite.

The acceptance criterion this round closes with evidence is the last one:
"content-addressed per the Arrangement/CompiledArrangement digest pattern
(#783)". `content_sha` (sha256 over format, NUL, content-or-URL —
`content_hash()` in `versions.py`) existed and was pinned for round-trip and
divergence, but the *content-addressing property itself* was not: nothing
pinned that the digest is a pure function of the carried content independent
of the row writing it. Three tests added to
`packages/maistro-design/tests/test_artifact_versions.py`
(`TestContentAddressing`):

- same content in different lineages, and under a different org/project via a
  directly-written human edit, shares one digest; the digest equals the
  documented `content_hash` formula; a one-byte change is a different address;
- blob content (empty content, stored URL) digests its URL, round-trips, and
  moves when the URL moves;
- the digest survives a store reopen of the same database.

`CompiledArrangement` itself is no longer in-tree (removed with the legacy
snapshots per SPEC-178), so the #783 reference is pinned via the in-tree
sha256-content-digest pattern (`content_hash`, same family as Canvas'
`canvas_state_digest`) rather than a literal source diff.
