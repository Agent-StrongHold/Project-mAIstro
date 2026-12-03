---
inventory-delta:
  packages/maistro-evolve/tests: +6
---
# 2651-ifeval-registry-contract

Issue #2651 (dead-end escalation from #2628) claimed the vendored IFEval
`instructions.py:113-122` contract methods — `build_description`,
`get_instruction_args`, `get_instruction_args_keys`, `check_following` — were
a call-it-and-crash dead end with zero overrides, and asked for the
instruction-family checkers to be implemented per the third-party reference
contract (or OSWorld's runner, or an explicit owner-ruling deferral for it).

At the lane's base (22a0182) the premise is stale and both acceptance branches
already hold in production: the four flagged lines are the vendored upstream
*abstract base*, all 29 concrete families override the full contract, and the
byte-pinned official grader runs them over the official 541-prompt corpus
(`test_ifeval_real.py`, 18/18 green with the `ifeval` extra;
`scripts/vendor_ifeval.py --check` green). OSWorld stays on its documented
deferral ruling (SPEC-202 §3, owners @BlakeMatthews-dev): `run_osworld` raises
honestly and is registered in no registry — pinned by `test_osworld.py`,
`test_fitness.py::test_unrunnable_osworld_is_not_gated`, `test_harness.py`,
and `test_cycle.py`.

The gap was that the registry-level fact — no *registered* family is a dead
end — was only pinned transitively by the optional-extra grader tests, which
skip on a bare install, exactly where a dead end could slip back in
unnoticed. The new `packages/maistro-evolve/tests/benchmarks/test_ifeval_registry_contract.py`
adds 6 node IDs:

- 3 static AST tests, stdlib-only, run on every install: the abstract base is
  the only class allowed raise-only contract stubs; no concrete class has a
  raise-only contract method; every class `INSTRUCTION_DICT` maps (read from
  source, keys evaluated through the upstream `_KEYWORD + "..."` constants)
  overrides all four methods with real bodies; the official corpus's kwargs
  cover every registered instruction id.
- 2 runtime tests gated on the same `ifeval_real.available()` probe the real
  harness uses: the source-derived registry matches the real one, and every
  registered family builds with its official corpus kwargs and returns
  contract-shaped results (`get_instruction_args` may be `None` per upstream).
- Both key regressions are mutation-verified: turning a registered family's
  method body raise-only again, or repointing a registry entry at the abstract
  base, fails the suite.

No production code changed; no test was removed or skipped.
