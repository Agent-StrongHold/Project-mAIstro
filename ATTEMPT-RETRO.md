# Attempt retro — lane L2827 repair round (issue #2827, PR #2839 head 8f9b130684)

## What I tried
- Reproduced every locally-runnable failing gate from the dispatch check-runs: ruff, ruff format, radon ratchet, xenon, bandit (SAST), vulture exact-debt-ledger, suite inventory, acceptance-state, mypy --strict, fitness suite, wheel import.
- Fixed the branch's circular-import regression: `fusion_fan_out.py` imported `maistro.graph.durable_runs` at module top level, closing store→graph→nodes→durable_runs→runs.store. Now lazy inside `_launch_lane` (agent_synth_dag precedent), plus a subprocess regression test pinning `import maistro.runs.store`.
- Removed genuinely dead code vulture flagged: `FusionDecideFailed` (never raised), `_cleanup_worktree` (never called).
- Refactored `fusion_decide._execute` (D 21) and `fusion_propose._execute` (C 11) into module-level helpers under the radon/xenon ceiling; radon gate 124→124 blocks, xenon 124=baseline, 0 module/average violations.
- Rewrote `fusion.judge`: real governed model-chat egress when a `binding_id` is declared (llm_summarize authority wiring: effect_context/registry/router), deterministic offline ranking otherwise with `fallback_used` recorded — no more fake "0.9 - i*0.1" mock scores. Implemented #2827's failing-required-tests ranking rule with an explicit rubric override, recorded in the output; stage-2 test summaries travel into scores and the proposal; lane identity is scrubbed from lane-supplied diff text (a test caught this leak).
- Fixed bandit B108: `/tmp/maistro-fusion` literals → shared `FUSION_WORKTREE_ROOT` (`tempfile.gettempdir()`) in `fusion_paths.py`.
- Amended `quality/vulture-baseline.json` per the lane brief's CI-repair authorization: +6 fusion node-class identities in `core-public-api-surface`, +27 fusion pydantic field identities in `pydantic-declarative-field`; renamed a local `all_passed` in `fusion_test_run.py` that had shadowed a recorded `schemas.py` identity (restores the recorded row without pruning it).
- Added 12 tests (judge 8, decide 4) + `docs/testing/inventory-notes/2827-fusion-canonical-graph.md` recording the +56 suite delta with its split (+23 this branch, +33 pre-existing develop-side staleness, measured by excluding the 4 fusion files: 20873 vs recorded 20840).
- Commands: uv run ruff (check/format), pytest (fusion/graph/fitness suites), mypy --strict, radon/xenon/bandit/vulture/suite-inventory/ac-state gates, uv build + clean-venv wheel import.

## What worked
- Circular-import fix: fitness suite went from collection error to 101 passed; clean-venv wheel import of `maistro.runs.store` + `maistro.graph.nodes` returns 0. This plausibly repairs the CI wave (postgres, coverage matrix, test job, wheel-imports).
- Gate battery now green locally: ruff (0), format (7963 files), radon (124=124, 0 new), xenon (124=baseline), bandit Medium+ (0), mypy --strict (923 files), suite inventory (exit 0), graph suite 2666 passed.
- Own tests caught two real contract gaps before commit: lane-identity leak via `diff_summary` (now scrubbed) and a parse gap (ranked_candidates validation moved into the fail-closed parser).

## What didn't
- `exact-debt-ledger` still fails: the 33 banked identities are not authorized by the trusted base (develop carries no fusion grants). Mechanically unresolvable here — `ratchet_provenance.load_authorizations` reads grants from the merge base, so a `quality/ratchet-authorizations.json` grant must land on develop first (two-merge rule). Candidate-ledger bookkeeping is now clean (unclassified 0, no prune/add deltas), so the gate passes the moment the grant lands.
- `check-ac-state` ratchet still fails: `design_coverage 41.5529 < floor 46.1598`. Pre-existing — CI shows "Quality / Acceptance state: failure" at the pre-repair head 8f9b130684, and this branch's docs/specs/notes-fold are byte-identical to develop. The remedies (prove decisions or `--bank` the floor) are ledger edits outside the authorized vulture-only amendment.
- Could not reproduce locally: docker-build, container scan, docker-rebuild-compare, Gate C, integration-scope, coverage-publisher floors (need services/CI event context). The circular-import evidence suggests most were downstream of the import failure.

## What might work next
- Land the vulture grant on develop: 33 entries keyed `packages/maistro-core/src/maistro/graph/nodes/fusion_*.py::unused class/variable '<name>'` with owner/issue #2827 — then exact-debt-ledger passes unchanged.
- Re-run CI after this repair: expect the import-wave jobs (postgres, coverage matrix, test, wheel-imports, docker build) to recover; verify the coverage publisher's diff-coverage floor on the fusion files specifically.
- Triage the design-coverage fall separately (owner decision: prove the underlying ADR decisions or bank the fall with justification) — do not fold it into #2827.
- The worksurface/API-identical-outcomes criterion (AC 6) and crash-recovery (AC 7) still lack dedicated executable tests; the HITL pause/resume path now has unit coverage but an end-to-end InMemoryDurableRunStore fusion execution test remains open.
