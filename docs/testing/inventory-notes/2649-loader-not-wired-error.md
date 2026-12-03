---
inventory-delta:
  packages/maistro-core/tests: +3
---
# 2649 — typed fail-closed marker for the unwired extension loader

Issue #2649 flagged `extensions/service.py` `load` as a dead-end stub
("NotImplementedError, zero overrides"). The AST claim conflates two
different things, and the tests added here pin the corrected record:

- `ExtensionCodeLoader.load` is a **Protocol seam**, not an unimplemented
  verb: the production implementation is `InProcessExtensionLoader`
  (`packages/maistro-core/src/maistro/extensions/isolation.py`, #970),
  pinned by `extensions/test_sandbox_runner.py::TestInProcessExtensionLoader`.
  The governed install flow resolves the declared extension reference to a
  verified manifest + bound payload before the seam is ever crossed, and
  fails closed on invalid manifests (`test_manifest_inspection.py`,
  `test_install_lifecycle.py::TestTruthfulActivation`).
- `UnwiredExtensionLoader` is the deliberate fail-closed **default** for
  deployments without an activation substrate (the #54 honest-dormancy
  pattern; see `docs/issue-2628-dead-ends-inventory.md` item 5). This round
  replaced its generic `NotImplementedError` with the typed
  `LoaderNotWiredError(ExtensionLifecycleError)` and exported it from
  `maistro.extensions`.

## packages/maistro-core/tests (+3)

`extensions/test_install_lifecycle.py::TestUnwiredLoaderTypedFailure`:

- `test_unwired_load_raises_the_typed_marker_directly` — calling the
  default loader raises `LoaderNotWiredError`, a lifecycle error that is
  **not** a `NotImplementedError`, naming the extension id/version.
- `test_install_failure_wraps_the_typed_marker_as_cause` — through the
  governed install boundary the outer `ExtensionLifecycleError` carries the
  typed marker as `__cause__`, the record moves to `FAILED` with the truthful
  reason, and nothing is active.
- `test_the_typed_marker_is_public_surface` — `maistro.extensions` exports
  the same class object and lists it in `__all__`.

Regression evidence: at develop base `22a018267` the loader raised
`NotImplementedError` and `LoaderNotWiredError` did not exist
(`git show 22a018267:packages/maistro-core/src/maistro/extensions/service.py`),
so the import and the typed assertions cannot pass against the base.