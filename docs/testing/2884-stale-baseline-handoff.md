# #2884 partial implementation handoff

## Delivered

`scripts/check-stale-baselines.py` is an explicit-input drift primitive. Run:

```sh
uv run python scripts/check-stale-baselines.py --inventory /path/to/inventory.json
```

The inventory shape is an object with `schema_version: 1` and a nonempty
`artifacts` list. Each record has exactly:

- `artifact`: repository-relative file path;
- `derived_from_commit`: full 40-character ancestor commit SHA;
- `derivation_paths`: nonempty, unique repository-relative literal paths,
  each present at the recorded commit;
- `sha256`: lowercase SHA-256 of the artifact bytes.

Source drift compares the named commit to the working tree, including staged
and unstaged modifications, deletions, and untracked/ignored additions under
registered directories. Unknown commits and malformed/empty records fail.
Register directories when newly added files must invalidate the capture.
This checks final content drift, not every intermediate historical edit.

## Explicitly NOT delivered / acceptance status

1. **Complete inventory: UNVERIFIED.** No production inventory is registered.
   Do not interpret the example schema as a complete census.
2. **PR CI integration: NOT IMPLEMENTED.** No workflow changed. The CLI requires
   an explicit inventory and cannot silently pass an empty default inventory.
3. **Capture-written, authenticated provenance: NOT IMPLEMENTED.** Hashes detect
   artifact edits only while the recorded digest is unchanged. Updating the
   digest and commit by hand can still pass; this primitive is not an attestor.
4. **First three artifacts: NOT REGISTERED.** At assigned HEAD the golden
   manifest is `tests/golden_baselines/manifest.json`, schema 1,
   `m1-pre-cutover-v1`, not v2. `quality/reachability-baseline.json` and
   `quality/model-egress.json` remain untouched. The current model-egress gate
   derives dispositions from other gated files (see `docs/quality-gates.md`),
   so do not assume the issue's older diagnosis describes current behavior.
5. **Stale/recapture self-check: primitive proven**, not production capture:
   `tests/test_check_stale_baselines.py` executes the CLI in disposable Git
   repositories and renders a toy fixture from the changed source.

## Next implementation boundary

Inventory the actual capture and classification consumers, including their
transitive derivation inputs and capture implementation. Establish a reviewed
registry from the trusted base, then implement independent replay adapters
that rerun real captures and compare bytes. A candidate-generated receipt or
self-hash alone must not authorize its own provenance. Preserve the separate
ratchet grants and trusted-base authority required by ADR-083126-5e62;
ADR-082526-547c still governs suite inventory deltas. No ledger/grant edits
were authorized in this implementation lane. No execution, event, or Goal
store paths changed.

Only after authentic production captures and exhaustive registration should
the check become required PR CI. Do not register the old v1 golden fixture
with a new commit merely to turn the check green.

## Validation

- `uv sync --locked --extra dev`: passed.
- `uv run pytest tests/test_check_stale_baselines.py -x -q`: 19 passed.
- `uv run pytest tests/test_check_stale_baselines.py tests/test_check_suite_inventory.py -x -q`:
  107 passed after dev sync.
- `uv run ruff check .`: passed.
- `uv run ruff format --check .`: passed after two targeted wrapping fixes.
- `uv run python scripts/check-suite-inventory.py --show`: parsed the delta
  ledger successfully; this is NOT a full-suite collection comparison.

Prior supplied retrospectives repeatedly discuss unrelated #2827 fusion work.
They are not evidence for this issue. The assigned job directory supplied no
`check-*.log` files. No remote mutation or develop synchronization was needed.
