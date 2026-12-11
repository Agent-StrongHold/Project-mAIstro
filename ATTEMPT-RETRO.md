# ATTEMPT-RETRO — lane L912 (epic #912 decomposition), job 2502c9d3027d484087c634e93972f80e

## What I tried
- Read dispatch-context.json (issue #912 body, 40 comments, parent #879 contract, timeline xrefs, PR #2587 evidence). No check-*.log files exist in the job directory (recorded: not found; skipped).
- Discovered the special deliverable already landed: `docs/planning/epic-912-slices.md` + `.json` merged via PR #2587 (commit b2e0eb934c), present at exact starting head 47fe63e702.
- Verified the JSON against the supervisor contract: array of 7 items, each exactly {slug,title,p}, kebab slugs, p in P0..P3.
- Verified every seam/ADR claim in the slice plan against reachable code at this head (see What worked).
- Ran `uv run python scripts/check-doc-links.py` and `scripts/check-backlog-consistency.py`.
- Decision: no doc edits — the plan is accurate, covers all 9 candidate research directions, and preserves the canonical Goal->Graph->Run->NodeRun->Attempt contract. Only diff this round: this retro file (mandatory per addendum; reconciled against "only allowed diff is the two docs" — those docs already exist, and the retro is a required process artifact, not product code).

## What worked
- JSON schema check: 7 items, exact keys, valid priorities (python assert script, exit 0).
- All 17 seam paths exist under packages/maistro-core/src/maistro (runs/admission.py, orchestrator/master.py, a2a/, waves/ensemble.py, runs/aggregation.py, graph/depth.py, graph/nodes/agent_delegate_remote.py, orchestrator/hierarchy.py, agents/spawner/variant_selector.py, agents/hyperagent.py, agents/tournament.py, graph/compaction.py, collaboration/session_collab.py, graph/durable_runs/executor.py, security/dag_shape/, security/delegability/evaluator.py, graph/node_types.py).
- Specific claims verified: MAX_NODE_VISITS = 8 (graph/durable_runs/executor.py:66); RUN_TERMINAL_PRECEDENCE (runs/aggregation.py:20); DelegationRefused/DelegationBudget (a2a/broker.py:39,44); ResultComparator (orchestrator/waves/ensemble.py:206); subgraph type (graph/node_types.py:157); Spawner.spawn (agents/spawner/spawner.py:76); VariantSelector (variant_selector.py:27); ContextCompactor (graph/compaction.py:16); unused depth helpers banked in quality/vulture-baseline.json:777-778.
- ADR statuses match plan: 009 Accepted, 007 Accepted, 058/071/101/060/100126-b118 Proposed.
- check-doc-links.py: 3972 files scanned, 0 broken links, exit 0. check-backlog-consistency.py: OK 167 items, exit 0.
- Research note docs/research/912-multi-agent-organization-delegation-topology.md exists (PR #1962 mapping, all leaves WATCH).
- BACKLOG.md contains 0 `m8m-` entries — slices not yet seeded; supervisor seeding from the JSON remains the pending downstream step.

## What didn't
- Prior attempts (3/3) died on provider errors before producing work, e.g. verbatim: `413: {"message":"Request too large for model 'openai/gpt-oss-120b' ... Limit 8000, Requested 9061"}` and `429: insufficient credits`. Nothing to salvage from them; no uncommitted work existed (git status clean at start).
- Job-directory check-*.log files referenced by the prompt do not exist (`ls check-*.log` -> exit 2); deterministic-check evidence could not be inspected, so acceptance was re-proven locally instead.
- GitHub sub_issues API returned 0 children for #912 — the epic has no registered leaves yet; the slice plan is the decomposition source, consistent with the lane's special deliverable.

## What might work next
- Supervisor: validate `docs/planning/epic-912-slices.json` (already schema-checked here) and seed the 7 slices into the backlog; they are not in BACKLOG.md yet.
- Owner review of PR #2587's plan is the remaining human gate; no code repair is indicated by any evidence gathered this round.
- First implementation slice should be S1 `m8m-harness-baseline` (P0); S2/S3/S4 parallelize after it.
- Keep future L912 prompts small (prior 413 was a TPM limit): pass file paths, not full dispatch bodies.