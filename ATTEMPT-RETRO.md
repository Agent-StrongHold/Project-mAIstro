# ATTEMPT-RETRO — lane L3116 (epic decomposition, job 11ae907b4518430590dc432fbad633f5)

## What I tried
- Read the job manifest (`checks: []` — no check-*.log files exist in this job directory), the dispatch
  context (epic #3116 body, 11 comments, parent #3114, #15, #56, #1195, #3126, #3127, #3138, #3120), and
  the #3150 design map (`docs/architecture/provider-independence/README.md`, SPEC-121926-1a3d,
  ADR-121926-3807/-d5af).
- Measured the code at head `0857318467`: runtime import of `services.chat_completion`/`chat_gate` to
  diff the four name tables; read `chat_completion.py:189-205, 1009-1200, 2518-2660, 3600-3784`,
  `routes/widgets.py:38-180`, `services/airtable_cache.py`, `services/mcp_client.py:163-190`,
  `maistro-canvas/frontend/server.js:512-810`, `maistro/tools/git/{server,github_worksurface}.py`,
  `maistro/graph/nodes/{jira_poll,airtable_poll}.py`, `quality/{direct-effect-call-sites,
  shipped-surface-truth,model-egress}.json`.
- Ran: `uv sync --locked --extra dev` (worktree had no venv; `.venv` is gitignored);
  `pytest tests/test_chat_voice_gates.py -k "...3 #3149 tests..."` → 3 passed;
  `scripts/check_direct_effects.py` → 45 sites, exit 0; `scripts/check-shipped-surface-truth.py` → exit 0;
  `check-retired-guidance.py`, `check-release-consistency.py`, `check-backlog-consistency.py` → exit 0.
- Wrote `docs/planning/epic-3116-slices.md` (measured state, owner reconciliation, 6 slices with
  scope + acceptance + deps) and `docs/planning/epic-3116-slices.json` (6 items, exact keys) and
  validated the JSON contract with a script. No product code, ledger or gate touched.

## What worked
- Runtime import beat AST parsing for table drift: registry 44 (40 ops + 4 aliases), catalog 37,
  policy 43, scopes 21; found `set_workspace_agent_persona` with no policy row and three dead
  `dashboard_edit` scope names — concrete evidence for "no dispatch on unknown names".
- Found the AC-3 divergence in one table: chat Jira posts a user PAT to hard-coded
  `https://jira.example.com` (`chat_completion.py:1009`), widget uses `JIRA_BASE_URL` at import,
  graph `jira.poll` already goes through a Binding; core providers `pm_polling.py` already exist.
- Found `shipped-surface-truth.json` labels the Canvas `/api/llm/*` vendor proxies `canonical`, and
  the forge `github_*` reads appear in no effect ledger — both feed slices 4 and 5.
- All three doc gates green; JSON validator confirms 6 slices, exact keys, md/json agree.

## What didn't
- First AST script failed: `AttributeError: 'Dict' object has no attribute 'keywords'`, then
  `TypeError: '<' not supported between instances of 'Constant' and 'Constant'` — abandoned for a
  runtime import (the venv had to be created first: "Creating virtual environment at: .venv").
- No check-*.log files to inspect despite the brief; prior attempts all died on provider errors
  (`400 ... thought_signature`, `429 ... quota exhausted`, `403 Authorization failed`), so there was
  no earlier verification claim to confirm or refute — everything was re-measured.

## What might work next
- Owner reviews `docs/planning/epic-3116-slices.md` and seeds the six slugs into the backlog.
- Slice 1 implementer: add route-level tests via `routes/chat.py::stream_complete` →
  `_gated_execute_tool` for removed/denied/approved-workflow/alias cases; keep the 3 #3149 unit tests.
- Slice 2: add `set_workspace_agent_persona` → `mutate` row; drop `create_widget`/`remove_widget`/
  `explain_widget` scope names; ship the four-table agreement fitness test with a counterexample.
- Slice 3: make chat Jira fail closed (`unavailable`) when no site is configured; never post a PAT
  to `jira.example.com`; leave the 10 `#1195` rows untouched.
- Slice 4: decide Canvas `server.js` status from packaging evidence; fix the `canonical` label.
