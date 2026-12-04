---
id: SPEC-287
title: Orchestra-theme cutover — the bee/hive branding is retired from the frontend
repo: maistro-engine
kind: spec
status: Implemented
created: 2026-12-04
accepted: 2026-12-04
implemented: 2026-12-04
history:
  - status: Proposed
    date: 2026-12-04
  - status: Implemented
    date: 2026-12-04
substrate: []
implements: []
related:
  - maistro-engine#SPEC-180
  - maistro-engine#ADR-020
contracts:
  - boundary
tests:
  - tests/test_check_frontend_no_bee_theme.py
  - packages/maistro-core/tests/config/test_first_run.py
  - packages/hive-conductor/backend/tests/test_setup_first_run_questions.py
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
---

# SPEC-287 — Orchestra-theme cutover (#2671)

## Owner direction

During live staging UAT the owner retired the bee theme: **"we went full
orchestra theme"**; all bee theming and naming are gone. That decision had no
issue, branch, or commit behind it — `origin/develop` still shipped
`<title>Hive Conductor</title>` and `shellTitle = "Hive Conductor"` on every
branch and worktree. This spec records the cutover that dispatches it, and the
vocabulary decisions taken in the absence of a ratified naming table
(#2671's blocker asked for one; the owner's in-issue direction is the only
ratified statement available).

## Vocabulary decisions (and their evidence)

Every replacement word below is already ratified somewhere in the repo; none
is invented. Where the owner must still ratify a detail, it is marked
**pending ratification** and is trivially swappable.

| Site | Was | Now | Grounding |
|---|---|---|---|
| Product display name (title, shell, wizard, login, docs, OpenAPI) | `Hive Conductor` | `Maistro Conductor` | README: the "Maistro products" family + the "Agent Conductor" app; the UI already carries `MAISTRO Model Hub`; shape parity with the old two-word name keeps layouts and e2e selectors stable |
| Instance noun in copy | `hive` | `workspace` | ROADMAP v1.0: "a **Workspaces** product"; the first-run copy already speaks of "your Workspace" everywhere |
| First-run / sign-in verbs | `launch the hive`, `enter the hive` | `launch your workspace`, `enter your workspace` | Same Workspaces noun; no invented metaphor in controls |
| Sign-in subtitle | `Sign in to your hive` | `Sign in to your workspace` | Same |
| Registration error | `invitation-only on this hive` | `invitation-only` (noun dropped) | Same |
| Wizard first step | `Hive` | `Workspace` | Same |
| Confirm-step card label | `HIVE` | `WORKSPACE` | Same |
| Decorative brand glyph | `🐝` / `\uD83D\uDC1D` | `🎼` | **Pending ratification** — "full orchestra theme" makes a score glyph the literal reading; `none` is the alternative the issue allows. Swappable at 4 sites (Onboarding, Login, Setup heading, deck template) |
| CTA buttons | `launch the hive 🐝` | `launch your workspace` (no glyph) | Icon policy for controls: none |
| Docs roles prose | `Queen (Conductor)`, `Drone` | `Conductor` / `Monitor`, with the wire slug in backticks | Backend role slugs are out of scope (below); the prose maps them honestly instead of carrying bee words |
| Setup router-model hint | `The queen bee's brain` | `The router's brain` | Describes the router model; no bee words |
| Debug console prefix | `[hive]` / `[hive:scope]` | `[maistro]` / `[maistro:scope]` | Devtools-visible output; package-family prefix |

## Enforcement (AC-1): the escape-aware gate

`scripts/check-frontend-no-bee-theme.py` (wired into `ci.yml`) fails the
frontend tree on the bee emoji in **any** textual form — literal U+1F41D, the
JS surrogate pair `\uD83D\uDC1D` (both orders), `\u{1F41D}`,
`\U0001F41D`, HTML entities — and on the retired vocabulary words
(hive, bee, swarm, honeycomb, "Hive Conductor", "Welcome to Hive"). The
escape-awareness is the point: of the 8 source lines carrying the emoji at
cutover time, 6 stored it as the surrogate escape, which a plain emoji grep
cannot see. `tests/test_check_frontend_no_bee_theme.py` pins each form,
the allowlist shapes, and that the committed tree passes.

## Out of scope (AC-4): non-UI identifiers, recorded not renamed

Renaming any of these breaks wire contracts, stored user state, or deployment
identity for zero user-visible gain. Each is allowlisted in the gate by shape
(not by file), so a new use is still visible in review:

- `hive-conductor` package / container / workflow slugs, and the boot-path
  CLI wording `✓ hive-conductor running` / `error: could not reach
  hive-conductor` (`services/cli_commands.py`, mirrored by `e2e/degraded-mode.spec.ts`).
- `hive_*` localStorage keys (`hive_onboarded`, `hive_last_surface`,
  `hive_appearance`, ...): renaming silently resets every returning user's
  UI state.
- `HIVE_*` environment variables (`HIVE_POC_MODE`, ...).
- `hive.rum.v1` — the committed RUM wire contract.
- `hive:8101` — the e2e compose hostname.
- Agent role slugs `queen | worker | scout | drone | guard` — backend
  `DAGNode.role` / seeded-agent wire values (`stores.py`); the frontend
  `Role` type mirrors them. UI copy no longer spells them out except as
  backticked wire values in Docs.
- `conductor_name` — the first-run question key and provisioned config key
  (its *default value* is user-facing and was cut over).
- `--honey-*` CSS color tokens — internal style tokens, not user-facing
  copy; the palette itself was not in the owner's direction.
- Backend docstrings that still say "Hive identity/user" surface through the
  generated client (`types.gen.ts`, `openapi.json`), both excluded from the
  gate as generated artifacts owned by the backend tree.

## What this spec deliberately does not do

- No package, container, env var, or route rename (recorded above).
- No visual-palette change; the owner's direction was theme *naming and
  copy*, which is what ships here.
- No claim that the glyph choice is final — it is marked pending
  ratification and lives at exactly four swappable sites.
