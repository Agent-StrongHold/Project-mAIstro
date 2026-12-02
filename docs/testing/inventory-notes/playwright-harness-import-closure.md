---
inventory-delta:
  tests/: +2
---

# Playwright harness image import closure (#1615 repair round)

CI-repair round for #1615: the hosted `hive-conductor-e2e-ui` job (run
46826317886) failed at bundle time — the spec's esbuild of the shipped
`DesignStudio.tsx` died with `Could not resolve ../lib/designLoop` /
`../lib/designLoopHost`. Both lib files predate the spec (they shipped with
#2615 and are not in PR #2638's changed-files set), so nothing in the diff
flagged them: `tests/Dockerfile.playwright`'s frontend COPY allowlist simply
never listed them, and esbuild resolves the page's relative imports against
the image tree (`/tests`), not the repo tree.

- `tests/test_playwright_harness_import_closure.py` (+2, static source scan,
  no fixtures): holds the incident's invariant closed from both sides.
  `test_allowlisted_frontend_files_form_an_import_closed_image` walks the
  repo-relative value-import closure of every frontend file the Dockerfile
  COPYs and asserts the closure is itself allowlisted — with esbuild's
  observable resolution semantics (explicitly `type`-marked imports are
  erased pre-resolution and impose no requirement; unresolvable specifiers
  fail too, since the image bundle would fail the same way). Shown failing
  against the pre-fix (develop) Dockerfile, naming exactly
  `frontend/src/lib/designLoop.ts` and `frontend/src/lib/designLoopHost.ts`
  and NOT demanding the type-only-imported `workspacePersonas.ts`;
  passing after the two COPY lines.
  `test_every_spec_referenced_frontend_file_is_allowlisted` closes the other
  half of the failure mode: every frontend file a spec references via
  `${SRC_ROOT}/frontend/src/...` or a spec-level `../../frontend/src/...`
  node import must be allowlisted, or the spec dies at import/bundle time
  before any assertion runs.

The behavioral claim is about CI-parity, not product code: the gate fails on
exactly the class of change that turned `hive-conductor-e2e-ui` red at head
d773050da (an allowlisted page importing an un-allowlisted module), and it
fails locally the same way it would fail in the hosted job. No claim is made
here about the hosted run itself; that remains a separate gate.
