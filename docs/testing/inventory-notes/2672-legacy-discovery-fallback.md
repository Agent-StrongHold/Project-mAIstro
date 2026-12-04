---
inventory-delta:
  packages/maistro-core/tests: +1
---
# #2672 — legacy install-dir discovery fallback

`packages/maistro-core/tests/cli/test_install_manifest.py` gains one node ID:
`test_locates_previous_name_source_dir`. The rename commit taught
`locate_install_root` to fall back to `PREVIOUS_SOURCE_INSTALL_DIR` (the
pre-rename curl-install default that `get.sh`'s `adopt_renamed_install` keeps
older installs living in, unmoved) after the new default; the test pins that
fallback — discovery from an unrelated CWD still finds an install in the
previous default directory when the new default does not exist. No test was
removed or renamed; every other suite is unchanged.

The same commit's tests isolate the default paths from the real `$HOME` by
monkeypatching both `DEFAULT_SOURCE_INSTALL_DIR` and
`PREVIOUS_SOURCE_INSTALL_DIR`; those are edits to existing nodes, not new
node IDs.
