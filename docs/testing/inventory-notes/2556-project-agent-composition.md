---
inventory-delta:
  packages/hive-conductor/backend/tests: +41
---

# 2556 Project composition — the persistent Agent composes Project widgets

Adds the Project-scoped composition authority (#2556) and its tests. The
measured delta is **+41 node IDs** in `packages/hive-conductor/backend/tests`
(4932 → 4973, collected with the suite's own CI recipe: bare
`REQUIRE_AUTH=false MAISTRO_DRY_RUN=1 python3 -m pytest
packages/hive-conductor/backend/tests --collect-only -q`).

`check-suite-inventory.py --update` was attempted first and could not complete
in this environment: it collects **every** suite, and the pre-existing
`extensions/reference-greeter` / `extensions/reference-gallery/*` collection
errors (services not running in this sandbox — the same environment
limitation the lane brief records as ~34 full-tree collection errors) abort it
before the note is written. Those suites fail identically at the base commit
`5d3ce4e6f` (verified on a throwaway worktree, then removed), so they are not
this change's drift. The delta above is the measured number for the one suite
this change touches, and `--suite packages/hive-conductor/tests` passes with
it recorded.

## What the 41 node IDs cover

Three new files, one per seam, matching the three acceptance seams of #2556:

- `tests/test_project_composition.py` (24) — the Project-scoped composition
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
  the HTTP route.
- `tests/test_project_widget_routes.py` (10) — the HTTP door: anonymous 401,
  non-member/missing/foreign all 404 (no existence oracle), viewer 403 on
  every write, revision-checked saves whose 409 carries the stored revision to
  retry against, pin as a presentation-only operation the Agent then cannot
  rewrite, preferences recorded and validated through the same service, and
  route+tool parity in one durable row.
- `tests/test_chat_session_project_scope.py` (7) — the durable session's
  Project scope: quick chat and full conversation share one row; scope is set
  only for Projects the owner can compose; a switch updates the scope; rows
  from before the field existed keep loading; the turn's binding parses only
  clean ids; stream done-frames carry the binding; and a turn bound to
  Project A composes A only, even after the session switched to B — the
  late-frame isolation the issue names.

No existing test was removed, renamed, or re-parametrized: two adjacent
suites (`test_home_layout_service.py`, `test_home_routes.py`) gained zero node
IDs — the additive optional `module` field on the shared `HomeRegion` is
exercised only by the new files.
