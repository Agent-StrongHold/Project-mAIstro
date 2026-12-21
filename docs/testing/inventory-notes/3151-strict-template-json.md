---
inventory-delta:
  packages/maistro-core/tests: +56
---
# #3151 strict template JSON boundary (partial delivery)

Round 1 added 23 executable cases in `workshop/test_template_document.py` covering duplicate
keys at envelope/template/opaque-seed depth, exact integer schema versions,
nonfinite constants and exponent overflow, unknown fields, malformed UTF-8/JSON,
byte/depth boundaries, escaped structural characters, canonical positive round-trip,
and nonfinite serialization refusal. Invalid imports run through the production
reference importer/runtime/stores and preserve an existing catalog entry and Home
revision. This is not an assembled host or PostgreSQL installation proof.

Round 2 (this change) adds 33 more cases in the same file, completing the envelope
part of the first acceptance bullet:

- **Safe YAML, same closed envelope.** `parse_template_document` now accepts a safe
  YAML document when the bytes are not JSON: aliases (cyclic and undefined included)
  and explicit tags refused pre-construction (`not supported`), duplicate and
  non-string mapping keys refused on the composed node tree (`duplicate` / `invalid
  template document key`), node-tree depth bounded by the same `MAX_DOCUMENT_DEPTH`,
  non-JSON YAML values (`.nan`, `.inf`, timestamps) refused (`not JSON-safe`), and
  multi-document streams refused. JSON-hook refusals (duplicate keys, non-finite
  constants, float overflow) are typed and are never rescued by a YAML re-read.
- **One canonical digest.** Both formats normalize to the same `WorkspaceTemplate`,
  the same `canonical_document_bytes`, and the same new `template_document_digest`
  (SHA-256 of the canonical bytes) — asserted across block/quoted/flow/reordered
  YAML variants against the JSON document, and distinguishing changed templates.
- **Canonical graph validation before writes.** A carried `run_graph_document` is
  re-validated through `maistro.graph.definitions.GraphTemplate` (the canonical
  graph layer's own model — no parallel graph implementation): malformed edge
  references and runtime-state smuggling (`run_id` in metadata) are
  `TemplateRejected` before any store write, proven via the full consumer with
  catalog and Home revision preserved, in both JSON and YAML form.

A mutation check (YAML fallback + graph validation disabled, everything else
identical) failed 30 of the 31 selected new cases, so the tests fail against the
behavior they name.

Before the round-1 repair, the duplicate schema-version consumer regression failed with
`Failed: DID NOT RAISE TemplateRejected` on starting SHA
`0857318467063b6aff2433620cc0b0e6d7afc84a`.

Executed validation (round 2, on the branch after merging origin/develop at
`eebe672ba4ef8a34f95a4919f0a84aa3e4ee08fa`):
- `uv run pytest packages/maistro-core/tests/workshop -x -q` — 105 passed (72 + 33).
- `uv run pytest packages/maistro-core/tests/conformance -q -k workshop` — 60 passed, 29 skipped.
- `uv run ruff check .` and `uv run ruff format --check .` — passed.
- `uv run python scripts/check-suite-inventory.py --suite packages/maistro-core/tests` — passed after recording +33 (net +56 on this lane's note).

Round-1 executed validation: workshop pytest 72 passed (importer coverage 97%),
ruff, check-suite-inventory (22,565), check-test-duplicates,
check-contract-markers, check-radon-baseline, check-reachability, CI-scope
check-vulture-baseline (1,256 identities, no ledger edits), targeted mypy — all passed.

## Remaining acceptance / ADR reconciliation

Accepted ADR-121326-2861 keeps the existing importer/store/runtime boundary; this
repair adds no store, scheduler or execution authority — the graph validation reuses
the canonical layer's validator inside the existing import boundary. ADR-121926-b398
is Proposed, not an accepted override. The existing implicit Home install behavior is
deliberately not presented as satisfying the issue's explicit-Project contract.

UNVERIFIED / not implemented here: namespaced extension-config allowance (unknown
fields are still refused wholesale), portable aliases and authorized remapping,
catalog-only preview and explicit Project targets, transactional
installation/idempotency/restart, approval diffs and upgrade CAS, two PG-backed hosts
with distinct bindings, and the install-semantics observations (implicit Home
materialization, fault-injected partial write, re-import Home revision increment,
unchanged wi-id/resource id/config copy). No full issue-closure claim is made.
