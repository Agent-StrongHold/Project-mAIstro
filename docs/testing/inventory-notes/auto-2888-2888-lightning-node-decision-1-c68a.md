---
inventory-delta:
  packages/maistro-core/tests: +4
---
# auto-2888-2888-lightning-node-decision-1-c68a — Lightning seed derivation paths (issue #2888 slice 2)

+4 tests, all in `packages/maistro-core/tests/identity/test_seed.py` (22 → 26). No
compensating removals; every other suite is unchanged.

Why: issue #2888 slice 2 (`lightning-seed-derivation-path`) adds the ADR-027 Node-infra
decision-3 Lightning paths (`lightning_node m/44'/9002'/0'`, `lightning_hot
m/44'/9002'/1'`, both secp256k1 via the new `9002'` entry in `_SECP256K1_COIN_TYPES`) to
the ADR-021 hierarchy in `packages/maistro-core/src/maistro/identity/_crypto.py`. The new
tests pin that behavior and prove two ADR-021 acceptance criteria (AC-3 reproducibility,
AC-5 lost-seed recovery) that the design_coverage floor ratchet counts:

- `test_lightning_paths_derive_secp256k1` — both new paths derive stable secp256k1 SEC1
  compressed keys, node ≠ hot, correct path strings.
- `test_lightning_paths_known_vector` — golden public-key bytes for the canonical
  all-abandon BIP39 vector at both paths (guards path/curve routing drift byte-exactly).
- `test_all_named_paths_reproducible_across_reinstalls` (`@pytest.mark.ac("ADR-021/AC-3")`)
  — two independent constructions from the same mnemonic produce byte-identical keys at
  every named path (now including Lightning).
- `test_lost_seed_recovery_identical_keys_at_every_path` (`@pytest.mark.ac("ADR-021/AC-5")`)
  — `generate()` → 24 words → `from_mnemonic()` reproduces identical keys at every path.

Existing suite behavior is otherwise unchanged: `_SECP256K1_NAMES` grew to include the two
Lightning names so `test_all_named_paths_derive` asserts the new paths' curve rather than
silently passing them as Ed25519. Non-`identity`-extra import behavior is untouched (the
lazy `ImportError` guard in `_crypto.py` is unchanged; `tests/identity/test_extra_guard.py`
still green).
