---
inventory-delta:
  packages/maistro-core/tests: +16
---
# 3075-lightning-seed-derivation-path

Added `packages/maistro-core/tests/identity/test_seed_lightning.py` (+16 node
IDs, 0 removed) for the slice `lightning-seed-derivation-path` of epic #2888
(issue #3075): Lightning node/wallet derivation paths in the ADR-021 seed
hierarchy for per-principal keys.

- Named paths `lightning_node` (`m/1017'/0'/0'`) and `lightning_hot`
  (`m/1017'/0'/1000'`) return stable compressed secp256k1 public keys (33-byte
  SEC1, 0x02/0x03 parity prefix) via `ConductorSeed.derive_named`.
- Determinism: same mnemonic -> same keys across reinstall/recovery at the
  named paths and per-principal slots 1/2 (mirrors ADR-021's recovery AC).
- Compartmentation: every named path yields distinct key material; the whole
  `m/1017'/...` purpose routes to secp256k1 (mainnet coin 0' and
  testnet/signet coin 1', apostrophe and `h` hardened notation) and near-miss
  purposes (10', 99', identity 9000') stay Ed25519.
- Guard: the Ed25519 `sign()`/`verify()` API refuses every Lightning path.
- Per-principal partition: principal 0 equals the named entries, node slots
  (accounts 0..999) and wallet slots (accounts 1000..1999) are collision-free,
  distinct principals derive distinct deterministic keys, and out-of-range
  principal indices fail closed with `ValueError`.
- Regression: pre-amendment named paths are byte-identical and the amendment
  is purely additive (`PATHS` grows by exactly the two Lightning names).

Also updated `_SECP256K1_NAMES` in `test_seed.py` (set constant only — node
count unchanged) so `test_all_named_paths_derive` expects the two new paths to
derive on secp256k1.
