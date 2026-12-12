---
inventory-delta:
  packages/maistro-turing/tests: +19
---

# Epic #27 slice 1 - Turing cognitive persistence on the canonical Goal model

Implements slice 1 (`turing-canonical-goal-persistence`) of the epic #27
decomposition (`docs/planning/epic-27-slices.md`): Turing's persistent active
goals become canonical `maistro.goals` Goals and its temporal self-context
becomes a verified reconstruction of provenance-carrying records.

- `packages/maistro-turing/src/maistro_turing/goal_persistence.py` (new):
  a stateless function surface (`hold_goal`/`revise_goal`/`close_goal`/
  `active_goals`/`read_goal`/`temporal_self_context`/...) composes the
  canonical authorized `ScopedGoalStore` by identity (fail-closed on a lookalike store or a blank
  principal/agent identity) and derives `TemporalSelfContext` from Goal
  revisions/recorded transitions plus episodic memory that names its
  producing Run (ADR-090226-9c3f). `verify_temporal_self_context` re-derives
  and refuses any divergence (forged entries, dropped provenance, stale
  snapshots, foreign scope) with `UnverifiableSelfContextError`. No Goal
  store, reconciler, scheduler, second agent identity, or self-model write
  path is introduced.
- `packages/maistro-turing/src/maistro_turing/bridge.py`: the validated
  episodic write seam (`store_episode`) gains optional producing-Run naming
  (`run_id`/`node_run_id`/`attempt_id`, what the caller names wins per the
  ADR) and optional canonical scope/agent attribution (`scope`/`agent_id`);
  blank values keep the previous behavior, so all pre-existing callers are
  unchanged.
- `packages/maistro-turing/tests/test_goal_persistence.py` (new, 19 tests):
  durable restart read-back over the SQLite Goal twin without forking;
  CAS/terminal-only lifecycle discipline through the authorized seam;
  composition-by-identity and fail-closed identity refusals (including a
  scope-less episodic read surface); composition onto the landed `self_edit`
  install (capability-gated); temporal self-context reconstruction with
  ambient and explicit producing-Run provenance; unprovenanced episodes
  excluded; forged/stale/foreign summaries refused (goals, transitions, and
  episodes); a revision pointer outside its chain refuses the derivation;
  degenerate path without an episodic store; two-Workspace
  unreadable/unwritable negatives (goals and Workspace-partitioned episodic
  scope — the decisive case is one principal belonging to two Workspaces on
  one episodic store: the derivation partitions episodes by the requested
  Workspace's canonical Project tree, and an episode forged across that
  partition refuses verification);
  the active-goal projection filtering before pagination (a newest raw
  window of other Agents'/terminal Goals cannot hide this Agent's active
  Goals) and paging by matching offset (sequential pages continue
  seamlessly; non-positive limit / negative offset refuse); verification
  reproducing a derivation recorded with wider-than-default windows
  (`TemporalSelfContext.goal_limit`/`episode_limit`); structural scans
  pinning "no second Goal model/runtime" and "no self-model writes" on the
  package source.

Validation: `uv run pytest packages/maistro-turing -q` 402 passed (399
baseline + 3); the three window/pagination tests were shown to fail against
the pre-salvage head (raw-window projection, default-window verification)
and the pagination test against the intermediate seam-offset-at-`offset`
state (double skip), so each pins the regression it names. `packages/maistro-turing/backend/tests/test_state_scoping.py
test_scope_isolation.py test_state.py` 45 passed (#859 regressions green);
`packages/maistro-core/tests/goals` 224 passed, 24 skipped; `uv run ruff
check .` and `uv run ruff format --check .` clean; CI's exact
`uv run mypy packages/maistro-core/src ... packages/maistro-turing/src ...`
battery: no issues found (915 files for the CI quality-mypy
`--strict packages/maistro-core/src` invocation; 1035 for the 7-package
AGENTS.md battery — re-verified 2026-12-11 at the develop-synced head
`7914d420cc`, after `uv sync --locked --extra bootstrap` installed the
bootstrap extra the strict scan imports); vulture per-identity ledger with
ci.yml's exact arguments: 1196 reviewed identities -> 1196 findings, no new
debt (re-verified at `7914d420cc`); reachability: no newly-unreachable
modules (75 unchanged); radon 124 -> 124; xenon CI-exact scan 124 blocks =
baseline, average axis clean; diff-coverage (turing producer): every
measured changed file >= 90% lines / >= 80% branch arcs,
`goal_persistence.py` fully covered.

Salvage round 2026-12-12 (head `a787e1fd13` + workspace-partition fix):
`temporal_self_context`/`verify_temporal_self_context` gain a required
`projects` resolver when an episodic store is composed — episodes are read
one bounded page per Project in the requested Workspace's canonical Project
tree (root first, BFS, capped), so a principal in two Workspaces never sees
the other Workspace's history and a store composed without the resolver is
refused rather than read principal-wide. The strengthened
`test_self_context_of_one_workspace_is_invisible_to_another` was shown to
fail against the pre-salvage head (`TypeError: ... unexpected keyword
argument 'projects'`); suite count unchanged (19 tests in the file, 264 in
`packages/maistro-turing/tests`, +138 in `backend/tests` = the 402 recorded
above), so the inventory delta stands as written.

Merge-queue repair round 2026-12-12 (head `def3c211afad` = develop sync to
`7375160644a6` merged; only conflict: the shared root `ATTEMPT-RETRO.md`,
resolved to this lane's retro per the per-lane pattern — develop adds only
the unrelated `docs/planning/epic-878-slices.*`; zero product-code delta):
the full battery was re-run at the merged head — `uv run pytest
packages/maistro-turing -q` 402 passed; goal-persistence file 19 passed;
#859 regressions 45 passed; ruff check + format clean (7940 files); CI-exact
10-package mypy battery: no issues in 1213 files; vulture CI-exact 1196 →
1196; radon ledger 124 → 124; reachability 75 unchanged; suite inventory
`packages/maistro-turing/tests` matches the recorded 264; merge-marker,
cross-package-imports, and backlog checks ok. The regression-pin claim was
independently re-proved in a throwaway worktree at `a787e1fd13`: the
strengthened two-Workspace test fails there with exactly `TypeError:
temporal_self_context() got an unexpected keyword argument 'projects'`.
