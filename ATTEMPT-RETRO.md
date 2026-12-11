# ATTEMPT-RETRO — lane L900, issue #900 (EPIC M8-B), job 67d0c8a7

## What I tried
- Read the dispatch context (`dispatch-context.json`): epic body, 25 comments,
  parent #879, the five leaf issues #914/#915/#916/#917/#919 and PR #2069's files.
  No `check-*.log` files exist in the job dir (`manifest.json` has `checks: []`).
- Re-verified every seam claim in `docs/research/900-…md` against code at
  `47fe63e70241` instead of trusting it: `providers/router.py` (select ignores
  `task`, `_satisfies` exclusion-only), `providers/types.py` (RouterBudget /
  RoutingTask fields), `router/scorer.py`, `router/filter.py`, `types/intent.py`,
  `classifier/engine.py`, `capabilities/model_chat.py`, `capabilities/invocation.py`,
  `types/memory.py`, `agents/base.py`, `agents/spawner/variant_selector.py`.
- Ran validation: `uv sync --locked --extra dev`; the five-leaf pytest set (154
  passed); `-k "m8b or m8e"` (227 passed); `ruff check` / `ruff format --check`;
  `check-doc-links.py` plus nine other doc/registry gates.
- Wrote the two planning deliverables only: `docs/planning/epic-900-slices.md`
  (7 slices, dependency order, per-slice scope + acceptance) and
  `docs/planning/epic-900-slices.json`; validated slug/priority consistency.

## What worked
- The prior "provider error" failures left no work in the tree — the branch was
  clean at the exact starting head, so nothing had to be salvaged.
- All 154 family tests still pass here, and `git log af79968833..HEAD -- <routing
  paths>` is empty, so the recorded numbers are intact at this base.
- `git show --name-status` on the five leaf commits proves the epic's
  "no product code touched" guardrail independently.
- Doc gates are cheap and decisive: `check-doc-links.py` (0 broken / 3974 files)
  is the real constraint on a link-heavy planning doc.

## What didn't
- My first draft repeated the research notes' claim that no per-task latency or
  outcome feedback exists. It is stale: `InvocationUsage` + `started_at`/
  `finished_at` are durable, and `CredentialRouter.record_outcome` runs in
  production per call. Symptom of the error: `grep -rn response_time_ms` showed
  readers (`outcomes.py:250`, `persistence/*_outcomes.py:290`) but no writer.
- I initially wrote "`packages/*/src` baselines are regeneration-tested" — wrong:
  `grep -rn docs/benchmarks tests/*.py` shows the checked-in baselines are
  refreshed by the manual bench workflows, not asserted by tests. Reworded.
- An ASCII dependency diagram with cross-column arrows rendered as noise; replaced
  with an explicit depends-on list plus a small graph.

## What might work next
- The supervisor should seed all seven slices; Slice 2 (`b3-production-eligibility-
  replay`) is the one to schedule first — it needs no telemetry, no credentials,
  and it is #916's own recorded "step zero of any incubation".
- If a future attempt edits this doc: keep JSON slugs byte-equal to the md
  `### Slice N — \`slug\`` headings, and keep every link relative so
  `check-doc-links.py` still catches drift.
- Note the stale claims in the landed research notes (#915/#919 "the #904 harness
  is not merged") — worth correcting in Slice 1 or 7, not by starting a new
  research leaf.
