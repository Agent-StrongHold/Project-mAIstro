---
inventory-delta:
  packages/maistro-ext-sdk/tests: +24
---
# 3018-ext-sdk-public-surface-snapshot

Twenty-four node IDs added under `packages/maistro-ext-sdk/tests` in one new file,
`test_public_surface_snapshot.py`, when the SDK's public surface got a snapshot lock
(slice `ext-sdk-public-surface-snapshot`, #3018, epic #938 — gap G3: "nothing fails in CI
when `maistro_ext_sdk.__all__` grows silently"). Nothing was removed or moved between
suites; the other 151 SDK node IDs are untouched.

The file holds a hand-maintained `SNAPSHOT` literal of the surface — package `__all__`,
`EXTENSION_CONTRACT_VERSION` + `SUPPORTED_CONTRACT_MAJORS` + schema `$id`, every manifest
model's fields with type and requiredness and the `extra` policy, the six closed
vocabularies, and the shape of the published JSON Schema — plus the machinery that
diffs it against the live SDK and names the ADR-100526-9c55 consequence of each change
class (additive → minor, breaking → major).

- `test_snapshot_matches_live_surface` (1): the lock itself.
- `test_snapshot_is_internally_consistent` (1): the snapshot could describe a real SDK.
- `test_shipped_example_keeps_validating_against_the_locked_surface` (1): the example
  validates through the public entry point, sits inside the locked field sets and
  vocabularies, covers the locked contract version, and passes the public JSON Schema
  out of process.
- `test_each_change_class_names_its_contract_consequence` (1): every row of the
  consequence table carries the bump its own name implies and cites the ADR.
- `test_every_change_class_is_reachable_by_the_diff` (1): a maximal stale snapshot emits
  every class exactly once (reorder as its own case).
- `test_maximal_drift_requires_a_major_bump_and_a_minor_one_is_inconsistent` (1).
- `test_classify_additive_vs_breaking` (9, parametrized one mutation per case).
- `test_version_move_and_consistency_follow_the_adr` (1).
- `_lock_failure_message`-based executions of the lock against a drifted SDK (8):
  export added → minor; export removed → major; breaking change with a minor bump →
  INCONSISTENT; manifest field optional/required/retyped (3, parametrized); version
  bumped alone → fails until recorded, no INCONSISTENT; reorder → cosmetic, still
  fails until recorded.

Executed evidence that the lock bites on real edits (each reverted before commit): adding
`VersionRange` to `__init__.py`, adding an optional `icon` field to `ExtensionManifest`,
and dropping `"irreversible"` from `EffectName` each produced exactly one SDK-suite
failure — `test_snapshot_matches_live_surface` — naming the change, its class, and the
required bump; editing the snapshot to drop `network` made the example test fail too.
