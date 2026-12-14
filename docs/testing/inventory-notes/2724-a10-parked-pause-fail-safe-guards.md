---
inventory-delta:
  packages/maistro-core/tests: +7
---
# 2724 parked-pause fail-safe guards (CI diff-coverage repair)

Adds
`packages/maistro-core/tests/graph/durable_runs/test_parked_pause_guards_2724.py`
(+7 nodes in `packages/maistro-core/tests`: 4 parametrized corrupt-entry
end-to-end legs + the reparked-wakeup leg + 2 direct-seam predicate probes).

## Why

Hosted CI was the last open evidence blocker this repair can address: at
`6ecaf21140` (PR #2751 head) the only failing required check of the full
Quality/coverage/SAST matrix is
`Coverage gate (publish-set floor + diff coverage)` — job 149526905212, whose
failing step is the **diff-coverage** one, with exactly one finding:

    packages/maistro-core/src/maistro/graph/durable_runs/executor.py:
    89.5% of 86 changed lines (need 90%);
    uncovered 551, 560, 563, 564, 577, 627, 787, 788, 789

Those nine lines are two distinct things, and this round repairs each per its
own evidence:

- **551, 560, 563, 564, 577, 627** — the fail-safe guards of the parked-frontier
  predicates (`_timer_resume_deadline`, `_parked_wakeup_at`, `_timer_due_pause`)
  for pause metadata a recovered durable row can carry in a shape the happy
  path never writes: a non-mapping entry, a non-string `resume_at`, an
  unparseable timestamp, a naive timestamp, and `pauses` metadata that is not a
  mapping. Each guard promises a specific answer (not wakeable / no wakeup /
  not due), not merely "no crash". The new suite pins those promises, the
  end-to-end legs through the public `run_durable_graph`/`resume_durable_graph`
  seam (corrupt one persisted pause entry behind a real park, resume after the
  original wakeup: the Run must re-park WAITING — never complete, which would
  mean the walker forgot a person-owed pause; never fail, which would mean one
  corrupt row downed the Run; the parked node body is never re-entered, and the
  corrupt row survives unconsumed), the direct-seam legs for the two guards no
  in-repo caller reaches (`_parked_frontier_members` already returned empty on
  the same metadata).
- **787, 788, 789** — a three-line guard added by 57122b78e4 inside
  `executor.py::_checkpoint_next_frontier`, whose only in-file caller is
  `executor.py::_fold_failures`, which itself has no callers anywhere
  (repo-wide grep, and CI's combined seven-producer coverage never executed
  line 787). The **live** advancing checkpoint
  (`authoritative_fold._checkpoint_advancement`, lines 400-402) carries the
  identical parked-members guard and is covered. Rather than bank measured
  coverage for an unreachable legacy fold, the vacuous edit was reverted, so
  the function is byte-identical to the develop base and the gate scores
  nothing for it.

## Coverage proof

Measured locally with the same source scope the CI producers use
(`coverage run --branch --source=packages/maistro-core/src/maistro` over the
new file alone): executor.py missing lines before — the six targets above; after
— none of 551/560/563/564/577/627 missing (verified via `coverage json`). The
end-to-end legs cover 551/560/563/564 through `_executable_frontier` →
`_timer_due_pause` → `_timer_resume_deadline` during the resume walk, and
re-hit them through `_reparked_frontier_state` → `_parked_wakeup_at` on the
re-park.

## Gates re-run after the change

`ruff check .` / `ruff format --check .` clean; durable-runs + interactions
1036 passed / 93 skipped / 4 xfailed; radon, vulture and certification gates
run at CI's exact argv (see `docs/testing/issue-2724-current-attempt.md`,
this round's entry, for the executed numbers).
