---
inventory-delta:
  tests/: +1
---
# fix-provenance-egress-derivation-paths-1346

Added `test_registered_derivation_paths_exclude_mutable_quality_ledgers` in
`tests/test_capture_baseline_provenance.py` (+1) to verify that `SPECS`
derivation paths only reference generator machinery and never mutable
`quality/*.json` data ledgers (preventing squash merge queue failures when
PRs retire entries from `quality/direct-effect-call-sites.json`).
