---
inventory-delta:
  packages/hive-conductor/backend/tests: +76
---

# 2556 Project composition — the persistent Agent composes Project widgets

Adds the Project-scoped composition authority (#2556) and its tests. The
measured delta is **+76 node IDs** in `packages/hive-conductor/backend/tests`
(4932 → 5008, collected with the suite's own CI recipe: bare
`REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 python3 -m pytest
packages/hive-conductor/backend/tests --collect-only -q`).

`scripts/check-suite-inventory.py` passes in full in this environment after a
`uv sync --locked --extra dev` aligned the worktree venv with the lockfile:
all 21 suites collect, extensions included, and the changed suite's count
matches. An earlier draft of this note recorded the extension suites
(`extensions/reference-greeter`, `extensions/reference-gallery/*`,
`packages/maistro-ext-harness/tests`) as failing collection "identically at
the base commit"; that comparison was an environment artifact — the throwaway
base worktree had a freshly synced venv while this worktree's venv was stale
(the extension packages were not installed in it). `uv.lock` and
`pyproject.toml` are byte-identical between base `5d3ce4e6f` and the change
head, and after re-syncing, the identical full gate passes here. The
"pre-existing ~34 full-tree collection errors" the lane brief mentions were
not reproducible as a property of either commit; do not cite them as drift
without re-checking venv state first.

## What the 76 node IDs cover

Two of them postdate the first draft of this note and bring it from +59 to
+61:

- `tests/test_chat_voice_gates.py` (+1) — the chat dispatch gate regression
  Codex's review demanded: `project_composition_context` was absent from
  `chat_gate.TOOL_EFFECTS`, so it defaulted to the `destroy` effect and
  `gate_tool_dispatch` answered `approval_required` — the Agent could never
  read the composition context it is told to consult. The test pins the
  read effect and the classification of the two mutation tools
  (`compose_project_adaptive`, `record_project_module_preference`) at the
  gate level, because the handler tests bypass dispatch entirely.
- `tests/test_project_widget_routes.py` (10 → 11) — malformed composition
  bodies (unknown region kind, bad region id, bad module id, bad resource
  type, duplicate ids, over-bounded layout) are client errors: the route
  converts the `HomeRegion`/`HomeLayout` conversion `ValidationError` into
  HTTP 422 on both the PUT and the adaptive POST instead of leaking a 500.
  Against the pre-fix routes the same payload escapes the handler as a raw
  `pydantic_core.ValidationError` (reproduced in a scratch worktree at the
  pre-fix head), so the test fails against exactly the regression it names.

Four seams, one per acceptance surface of #2556:

- `tests/test_project_composition.py` (38) — the Project-scoped composition
  service: (Workspace, Project) keying with no cross-Project leakage;
  empty-when-untouched Projects; revision conflicts explicit and recoverable;
  the Agent composing only unpinned space (pinned payload, pinned overlap,
  pin-100%, and the untouched-Project-is-composable journey); unknown-module
  refusal; a bounded first-party manifest; durable layout surviving a real
  SQLite close/reopen; module preferences validated, per-Project, counted,
  keeping their recorded why; fail-closed authorization (stranger, missing,
  foreign-Workspace Project are one denial; viewer reads, cannot write); the
  composition context carrying this Project only; and the chat tools bound to
  the turn's Project context — never a model argument — with parity against
  the HTTP route. The CI-repair round adds the refusal/degradation doors the
  diff gate measured: the canonical-key id door, the store resolution order
  (Container store first, canonical fallback, not-started engine degrades),
  authorization denial when no store is wired or the store rejects the
  lookup, unreadable layout rows and backend documents degrading to empty
  instead of raising, a refused write and a diverged read-back failing the
  save, the pin door's revision and unknown-region refusals, the context's
  canonical resource references (and a refusing store contributing none),
  the admission-side `_request_project_id` clean-id contract, and the
  tool-level malformed-payload / non-member / viewer refusals with nothing
  written.
- `tests/test_project_widget_routes.py` (11) — the HTTP door: anonymous 401,
  non-member/missing/foreign all 404 (no existence oracle), viewer 403 on
  every write, revision-checked saves whose 409 carries the stored revision to
  retry against, pin as a presentation-only operation the Agent then cannot
  rewrite, preferences recorded and validated through the same service, and
  route+tool parity in one durable row.
- `tests/test_chat_session_project_scope.py` (8) — the durable session's
  Project scope: quick chat and full conversation share one row; scope is set
  only for Projects the owner can compose; a switch updates the scope; rows
  from before the field existed keep loading; the turn's binding parses only
  clean ids; stream done-frames carry the binding; and a turn bound to
  Project A composes A only, even after the session switched to B — the
  late-frame isolation the issue names. The repair round adds the
  `get_session_workspace` seam contract: the row's own Workspace, or None
  for an id that names no session.
- `tests/test_auth_middleware.py` (+18) — the review round's regression lock
  for the app-gate carve-out (`services/authorization.py`):
  `TestPerMemberPresentationCarveout` pins that exactly the PUT/POST shapes of
  Home (#1048) and Project composition (#2556) writes are deferred from the
  app-level `workspaces.write` gate, while GET, DELETE, sibling Project
  writes (`…/projects/{p}/backlog`), sibling path spellings
  (`compositionX`/`compositionary`), too-short paths, and non-workspace
  paths still hit the gate — the last group asserted end-to-end through
  `required_permission` returning `workspaces.write`. Without it, a future
  edit could widen the carve-out into a general Project-write bypass with no
  failing test.

No existing test was removed, renamed, or re-parametrized: two adjacent
suites (`test_home_layout_service.py`, `test_home_routes.py`) gained zero node
IDs — the additive optional `module` field on the shared `HomeRegion` is
exercised only by the new files.
