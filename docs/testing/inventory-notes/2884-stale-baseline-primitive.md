---
inventory-delta:
  tests/: +19
---
# #2884 — stale-baseline drift primitive

`tests/test_check_stale_baselines.py` executes the public CLI in tiny real Git
repositories. Covers unrelated changes, staged/unstaged/committed source drift,
deletions, untracked and ignored additions, a deterministic toy recapture,
artifact-byte tampering, unresolved commits, malformed provenance and empty
inventories. This is not evidence of production capture authentication or of
complete repository inventory coverage. No production baseline is re-banked.
