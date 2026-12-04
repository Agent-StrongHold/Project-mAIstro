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
implements:
  - maistro-engine#ADR-020
related:
  - maistro-engine#SPEC-180
contracts:
  - boundary
tests:
  - tests/test_check_frontend_no_bee_theme.py
  - packages/maistro-core/tests/config/test_first_run.py
  - packages/hive-conductor/backend/tests/test_setup_first_run_questions.py
ac-modules:
  AC-1: '@tool/check-frontend-no-bee-theme'
  AC-2: maistro.config.first_run
  AC-3: '@flat/hive-conductor/routes.setup'
  AC-4: '@tool/check-frontend-no-bee-theme'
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

## Acceptance criteria

Every criterion is pinned by a test carrying `@pytest.mark.ac("SPEC-287/AC-N")`,
and the `ac-modules:` front matter names the module each criterion asserts
about, so the ladder can reach `reachable` instead of stopping at "a test
passed". The wording is #2671's own; the parenthetical evidence is what this
branch ships.

- [x] **AC-1** No user-facing bee/hive string and no bee emoji — **literal or
  `\uD83D\uDC1D` escape** — in `packages/hive-conductor/frontend`, enforced by
  an escape-aware grep gate in CI (`scripts/check-frontend-no-bee-theme.py`,
  wired into `.github/workflows/ci.yml`).
  `tests/test_check_frontend_no_bee_theme.py` pins the committed tree passing
  and each retired form failing it: the literal emoji, the surrogate pair in
  both orders, `\u{1F41D}`, `\U0001F41D`, and the decimal and hexadecimal HTML
  entities — the six escape-form sites the issue's method note showed a plain
  emoji grep reporting as two.
- [x] **AC-2** `<title>`, `shellTitle`, and the setup / login / docs /
  onboarding copy use the ratified orchestra vocabulary. The seam every served
  surface reads is `maistro.config.first_run.DEFAULT_CONDUCTOR_NAME`, pinned as
  a literal — not through the constant — by
  `test_conductor_name_default_carries_the_orchestra_vocabulary`; the DOM copy
  is asserted in the browser by the e2e specs under AC-3, and the retired
  vocabulary is held out continuously by the AC-1 gate.
- [x] **AC-3** `e2e/setup.spec.ts` and the BFF first-run contract tests assert
  the new copy. Across the real HTTP boundary,
  `test_the_served_conductor_name_default_is_the_orchestra_copy` pins
  `GET /v1/setup/questions` serving the orchestra default — that test carries
  `@pytest.mark.contract("boundary")`, which is the evidence for this
  document's `contracts: [boundary]` claim (ADR-032). In the browser,
  `e2e/setup.spec.ts`, `e2e/setup-model-discovery.spec.ts`, `e2e/app.spec.ts`
  and `e2e/fixtures.ts` assert the same copy.
- [x] **AC-4** Non-UI identifiers (`hive-conductor` package, `HIVE_*` /
  `MAISTRO_HIVE_*` env vars, `maistro-hive-conductor` container, `hive_*`
  storage keys, `hive.rum.v1`, agent role slugs, the `conductor_name` key) are
  explicitly recorded as out of scope — no silent half-rename. The record is
  the "Out of scope" section below, and the gate allowlists those identifiers
  **by shape rather than by file**, pinned by
  `test_out_of_scope_identifier_forms_do_not_fail_the_gate` and
  `test_the_identifier_allowlist_does_not_shield_brand_copy`: a new identifier
  use stays visible in review, and retired copy cannot ride in on an
  allowlisted line.

## What decision this implements

`implements: maistro-engine#ADR-020` (Setup Wizard — browser-first install
ceremony). ADR-020's step 1 is *"Name your conductor … flows into dashboard
header"*, and the ceremony it decides is exactly the surface this cutover
changes: the wizard's copy, the served first-run declaration the wizard seeds
from, and the product name the app declares about itself. The claim is that
narrow. ADR-020's other acceptance criteria (browser matrix, smoke tests,
resume across crash) are untouched by this spec and stay unticked there.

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
`\U0001F41D`, HTML entities — the decimal one derived in test from `0x1F41D`,
because the pattern was first committed as `&#128137;`, which is U+1F489 — and
on the retired vocabulary words
(hive, bee, swarm, honeycomb, "Hive Conductor", "Welcome to Hive"). The
escape-awareness is the point: of the 8 source lines carrying the emoji at
cutover time, 6 stored it as the surrogate escape, which a plain emoji grep
cannot see. `tests/test_check_frontend_no_bee_theme.py` pins each form,
the allowlist shapes, and that the committed tree passes.

The gate's scope is the shipped UI tree, `packages/hive-conductor/frontend`.
The live-stack suite under `packages/hive-conductor/tests/e2e/` sits outside it
deliberately: three of its specs assert the *absence* of retired copy
(`getByRole("heading", { name: "The Hive" })` … `toHaveCount(0)`,
`not.toContain("loading hive...")`), so a word-matching gate would flag the
very assertions that hold the retirement in place. That suite's positive
assertions were cut over by hand in this change and are named under AC-3.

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
