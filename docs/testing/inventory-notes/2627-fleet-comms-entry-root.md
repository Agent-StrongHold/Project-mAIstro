---
inventory-delta:
  packages/maistro-core/tests: +1
---
# 2627-fleet-comms-entry-root

CI-repair follow-up to `2627-fleet-comms-layer.md`: the diff-coverage gate
failed `maistro.fleet_comms/__main__.py` at 0% because nothing the core
producer runs executes the `-m` module — the reachability root added for
SPEC-286's production entry point (`python -m maistro.fleet_comms`) pointed at
code no suite executed.

`test_cli.py::test_dunder_main_module_is_the_batch_driver_entry` closes that
hole the way the `maistro_rsi.__main__` precedents do: a plain
`importlib.import_module("maistro.fleet_comms.__main__")` takes the guard's
false arc, and `runpy.run_module("maistro.fleet_comms",
run_name="__main__")` is byte-for-byte what the `-m` invocation executes —
asserting the dispatch raises `SystemExit(0)` after printing the digest.

One node ID added under `tests/fleet_comms/test_cli.py`, no removals. The
test carries `@pytest.mark.ac("SPEC-286/AC-7")`, so the acceptance-state
markers report moves with it (report-only; no AC id is added).
