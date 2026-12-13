## What I tried

- Salvaged the mid-merge state left by the rate-limited prior attempt (MERGE_HEAD
  78980f73d2 = origin/develop ancestor, staged auto-merges intact): resolved the
  single conflicted file (`ATTEMPT-RETRO.md`, per-lane scratch) by keeping this
  lane's version and committed the merge as 09ff216ab1. No reset/clean/restore.
- Reproduced the CI failure: `python -m pytest packages/hive-conductor/backend/tests/test_design_packs_route.py`
  → `test_it_lists_exactly_the_eight_shipped_packs` FAILED (12 packs listed).
- `packages/hive-conductor/backend/tests/test_design_packs_route.py`: updated the
  pin to the twelve shipped packs (renamed test), module docstring names the M3-E
  cohort (#2867), and `test_canvas_is_a_binding_not_a_pack` now asserts the
  cohort's canvas shape (only social_media_workshop binds canvas).
- `packages/maistro-design/src/maistro_design/packs/artifacts.py`: real shell
  defect found while writing the cohort payload-kind pin — `payload_model()`
  documented "or `None`" but raised KeyError for a declared kind with no
  registered schema (caught only ValueError), making `parse_pack_artifact`'s
  step-3 PackArtifactError fail-closed unreachable for the three new kinds.
  Fixed: `except (ValueError, KeyError)`.
- `packages/maistro-design/tests/test_packs.py`: two new named pins —
  `test_m3e_workshop_backends_match_the_issue_contract` (exact backend sets per
  issue bullets) and `test_m3e_payload_kinds_are_named_and_fail_closed`
  (schema-less kinds fail closed; the workshop's operations_plan reuses the
  registered OperationsPlan schema and validates a real emission).
- New inventory note `docs/testing/inventory-notes/2867-m3e-cohort-contract-pin.md`
  (delta +2) recorded via `check-suite-inventory.py --update`, prose written.
- Gates: full hive backend suite, full maistro-design suite, full-tree suite
  inventory, ruff check+format, vulture with CI argv, mypy 10-package argv,
  promotion surface, radon, reachability, shipped-surface truth; snapshot →
  JSON → `pack_from_snapshot` round-trip executed for all 4 new packs.

## What worked

- The merge salvage: `git commit` completed the ort merge cleanly (09ff216ab1).
- Full hive backend suite on the committed head: **5424 passed, 125 skipped,
  0 failed** (8:57) — the exact CI `test` job assertion failure is gone.
- Full maistro-design suite: 782 passed, 1 skipped (783 collected = 781+2).
- Full-tree `check-suite-inventory.py`: ok, 21 suites, 41274 unique identities.
- ruff check/format clean (7978 files); vulture CI argv 1196→1196 exit 0;
  mypy "Success: no issues found in 1204 source files"; promotion surface,
  radon 124→124, reachability, shipped-surface all exit 0.
- Non-vacuity proofs: the KeyError test failed against the pre-fix shell;
  the backends pin failed when plant_shop.yaml was mutated to add canvas
  (manifest then reverted byte-exact; `git diff` clean).

## What didn't

- The prior round's claim "payload_model() returns None and judged emissions
  fail closed" was false for the new kinds — nothing had actually called it
  with them. My first version of the payload-kind test caught both the
  KeyError crash and (after that fix) the wrong assumption that all three new
  kinds are schema-less: social_media_workshop's judged kind `operations_plan`
  is registered (OperationsPlan reuse) — the test now names that split.
- `uv run python` at the repo root cannot import maistro_design; needed
  `uv run --package maistro-design` for the round-trip probe.
- `PackManifestSnapshot` is digest+body (no `model_dump`); the round-trip
  probe serializes body+sha256 through JSON instead.

## What might work next

- Optional thickening (deferred by prior rounds, unchanged): payload models
  for InventorySnapshot/CurriculumOutline/Manuscript + whitelist entries +
  manifest 2.0.0 bumps — now guarded by
  `test_m3e_payload_kinds_are_named_and_fail_closed` as a conscious edit.
- When #2866's JSON workspace-pattern importer lands in-tree, these four
  patterns may need JSON exports alongside the YAML manifests.
- CI noise only: "Event loop is closed" teardown warnings remain documented
  pre-existing noise (quality.yml:115-117), not failures.
