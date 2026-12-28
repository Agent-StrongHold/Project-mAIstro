---
inventory-delta:
  tests/: +2
---

# Dependency advisory triage

`tests/test_check_direct_dependencies.py` checks that a triaged advisory blocks
once a fix exists and that `PIL.ImageMath` stays unused.
