---
inventory-delta:
  packages/maistro-core/tests: -37
---
# 3384-wave-lifecycle

The separate wave executor is gone. Planning and comparison tests stay, and
the executor cases in `test_ensemble.py` leave with the class they covered
(31 collected cases become 12). One remaining case refuses a wave that names
no agent. `test_wave_lifecycle_retirement.py` adds 5
cases that the executor, its planner entry points, and `WaveHandle.status`
are absent, while fan-out width and canonical plan loading still work.
`test_recovery_compatibility.py` stays at 7 cases, now against canonical
`resume_durable_graph`. The m8m research harness drops from 56 cases to 33
because the wave-executor checkpoint, timeout, and recovery measurements are
replaced by the canonical fan-out fold. Fan-in and the m8a8 replay harness
keep their collected counts.
