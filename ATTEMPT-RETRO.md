# ATTEMPT-RETRO — issue #104 epic decomposition (lane L104, verification round)

## What I tried
- Starting head `48a74f52` already **is** the decomposition commit
  (`docs/planning/epic-104-slices.{md,json}` + retro), tree clean; the two later
  jobs on this lane died at launch on provider 403/credit errors. Round = verify
  and repair, not rewrite.
- Re-derived every file:line claim against the tree (38 distinct file refs
  resolved; ~45 anchors checked with `grep -n`/`sed -n`): harness.py
  :9/214-229/231-236/250/259/266, verdict_probes.py:509, eval_metering.py:218,
  lift_matrix.py:261, evidence_manifest.py:104/601, arc_agi.py:77/92-102/439-440,
  fitness.py:187, cycle.py:471-512/501-506, osworld.py:28, ifeval
  instructions.py:114-123, capabilities harness_runner.py:41/44,
  slots/harness.py:148, harness_manager.py:53, protocols.py:48-51,
  tools/sandbox/workspace.py:23-28/67-71.
- Cross-checked header facts against `dispatch-context.json` (#104/#450/#8/#852/
  #854/#2651 bodies, PR #2528 meta + 33-file list, #2651's closing comment).
- Ran the focused tests the claims rest on, repaired md + json, re-validated the
  JSON contract programmatically, ran the docs-relevant gates, committed.

## What worked
- "Grep for producers/callers, not module existence" still holds:
  `build_lift_report` and `RefusedDiff` have zero non-test callers/producers.
- `uv run pytest packages/maistro-evolve/tests/test_{evidence_manifest,lift_matrix,arc_agi_benchmark,harness,cycle,verdict_probes,eval_metering,fitness_transfer_gate}.py packages/maistro-evolve/tests/benchmarks/test_{osworld,ifeval_registry_contract}.py -q`
  -> 247 passed, 2 skipped.
- Gates green: `ruff check .` ("All checks passed!"), `ruff format --check .`
  (7929 files), `scripts/check-doc-links.py` (0 broken), backlog consistency
  (OK: 167 items), `scripts/check-retired-guidance.py` (ok).
- Reading a referenced issue's *closing comment*, not just title/body, exposed
  the stale claim below.

## What didn't
- Prior gap 6 ("Two DEAD-END adapters are unresolved ... owner ruling is not
  recorded anywhere in the tree") was wrong: `docs/issue-2628-dead-ends-inventory.md`
  row 9 -> IFEval lines are "the vendored `Instruction` **abstract base**; every
  concrete checker overrides all four methods"; `docs/testing/inventory-notes/2651-ifeval-registry-contract.md`
  -> "the premise is stale ... OSWorld stays on its documented deferral ruling
  (SPEC-202 §3, owners @BlakeMatthews-dev)"; #2651 closed 2026-12-03 as
  "Implemented and merged - reconciled close" (PR #2655). Repaired: gap 6
  rescoped to the genuinely unrecorded epic-level disposition; Slice 6 rescoped
  to run identity (slug now `m4g-evidence-run-identity`); OSWorld residual moved
  into Slice 7's mapping.
- Smaller stale facts fixed: "38 unit tests" -> 41 collected; fresh-workspace
  grep has 3 unrelated docstring hits (not "only the two lines"); run id built
  at `cycle.py:505-506` (not `:505`); `subprocess_harness` is the base class of
  the 4 registered providers, not a fifth.
- `check-suite-inventory.py` not run to completion: diff adds no tests, so no
  delta is owed; the full-tree collection errors are environmental, unchanged.

## What might work next
- Supervisor: seed the 7 slugs as-is; slice 6's slug changed - don't seed
  `m4g-evidence-identity-and-disposition`.
- Slice 1: start from the `llm_call` seam (`harness.py:231-250`) and
  `resolve_harness_runner` (`slots/harness.py:148`); `GuardedHarnessRunner`
  stays the only door.
- Slice 6: bind `<directory name> == manifest.run_id` in
  `load_evidence_manifest` (`evidence_manifest.py:621`); checksum already covers
  `run_id` (`:357-361`, `:403-413`).
- Future rounds: `grep -rn <issue-number> docs/` before trusting any "not
  recorded anywhere" claim.
