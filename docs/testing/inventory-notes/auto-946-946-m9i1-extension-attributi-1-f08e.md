---
inventory-delta:
  packages/maistro-core/tests: +14
---
# M9-I1 tool-seam attribution (#946 slice 1 / #976): 14 new cases

## What moved and why

Slice 1 of the #946 decomposition
(`docs/planning/epic-946-slices.md`, `m9i1-extension-attribution-seams`)
wires the existing `extension-attribution:v1` carrier through the last
extension execution seam that recorded effects without exact extension
identity: third-party tool execution
(`maistro/extensions/tool_skill/`). Registration now validates an optional
install-record attribution fail-closed against the contract
(`registration.py`), `tool_binding()` stamps the version-tagged payload into
`config["extension_attribution"]`, the resolver-side provider declares the
identity so `ResolvedBinding.from_provider` captures it into Invocation
snapshots even for bare caller Bindings (`execution.py`), outcomes carry the
identity, and each terminal dispatch emits one structured log line naming
extension/version/publisher/digests only.

The +14 are all in the new
`packages/maistro-core/tests/extensions/test_tool_skill_attribution.py`
(12 test functions, two parametrized ×3 and ×1 — 14 collected node IDs):

- 5 pin fail-closed registration (identity mismatch ×3 parametrized, foreign
  manifest digest, payload round-trip on the Binding);
- 5 pin evidence surfaces (terminal audit event provenance + untouched
  correlation fields, attributed policy refusal, bare-Binding snapshot,
  resolver-provider declaration, undeclared tool emitting no provenance);
- 1 pins historical decodability after upgrade and removal;
- 2 pin telemetry safety (attributed log line with no secret material;
  unattributed log claiming no identity) — plus the install-record
  end-to-end case through `ExtensionToolRunner`.

No existing test moved, was renamed, or was re-parametrized; the other files
in the suite collect identically.

## Verification recorded

- `uv run pytest packages/maistro-core/tests/extensions -q` → 1344 passed,
  5 skipped (was 1330 passed before this change: +14);
- `uv run pytest packages/maistro-core/tests/capabilities -q` → 870 passed,
  10 skipped (unchanged);
- `uv run ruff check .` and `uv run ruff format --check .` clean on the
  changed paths;
- `uv run mypy` over the canonical seven-package src set: no issues in 979
  source files.
