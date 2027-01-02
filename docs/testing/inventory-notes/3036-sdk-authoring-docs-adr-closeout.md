---
inventory-delta:
  tests/: +12
---
# 3036-sdk-authoring-docs-adr-closeout (+12)

<!-- Say what moved and why, not just how much. The count alone hides
     compensating changes; that is the case these notes exist for. -->

Issue #3036 (slice `sdk-authoring-docs-adr-closeout` of epic #942) adds the
M9-E SDK authoring page (`docs/extensions/sdk-authoring.md`), links it from
the authoring guide and the extensions README, and promotes the connector
SDK decision record `ADR-100526-be49` from Proposed to Accepted with
implementation evidence recorded (front matter, history entry, Compliance
section, and the derived ADR-INDEX row via `check-adr-index.py --fix`).

The 12 new cases in `tests/test_sdk_authoring_docs.py` are structural
contract tests pinning the new docs to production reality (docs-only change;
no product code, no fixture, no parametrized expansion beyond the 3-way
SDK-module loop):

- 3 cases pin `ADR-100526-be49` consistency: front matter `status: Accepted`
  with an `accepted:` date, a promotion history that starts at Proposed and
  ends Accepted, and an ADR-INDEX row (id, status, accepted-date cells)
  agreeing with the front matter per the index gate's front-matter-is-
  canonical rule.
- 1 case requires the ADR to carry a Compliance section naming the landed
  surface (`maistro.connectors`, `run_connector_conformance`,
  `test_m9e_family_install.py`, the authoring page).
- 3 cases (one per SDK module) parse every `from maistro.<sdk> import (...)`
  statement in fenced python blocks of the authoring page and require each
  name to be a real export of that module — the page can only teach
  importable production surface.
- 1 case parses every `maistro <sub> <cmd>` head in fenced bash blocks and
  requires the command to be registered on the corresponding Typer app
  (root `maistro.cli`, `connectors`, `extensions`, `extension`).
- 1 case parses every `uv run pytest <path>` flow in the page and requires
  the path to exist in the tree — every documented command must match a
  wired CI or test flow.
- 2 discoverability cases: the authoring guide and the extensions README
  link the new page, and the page links ADR-105, ADR-100526-be49, the
  authoring guide, and the tool/Skill contracts page.

Regression value: the import pin was exercised against simulated drift (a
documented-but-gone `SyncEngineV2` name fails loudly), and the whole file
failed 3/12 on the first draft of the page (missing tool_skill import
block, unpinned index cells) before the fixes — the pins bind to the page
they name.
