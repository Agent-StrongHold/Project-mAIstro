# Workspace UX concepts: handoff

**Status:** concept and design exploration, 15 Dec 2026. Nothing here is a
merged product decision until it lands in an issue or ADR (see
[LANDING-PLAN.md](LANDING-PLAN.md)).
**Branch:** `concept/workspace-ux-prototype` (local, not pushed). Options, not
for merge.
**Live gallery (private artifact, owner shares it):**
https://claude.ai/artifact/HhmW1x1EG55DbPd2eHMgZY

This folder is meant to be enough to pick the work up cold: what was
explored, what the owner decided, what exists in code, what is missing, where
each decision should land, and the full HTML/CSS/JS of every example.

## What is in this folder

| Path | What |
|---|---|
| `README.md` | This handoff |
| [`LANDING-PLAN.md`](LANDING-PLAN.md) | Where each decision lands: issues to amend, ADR to write, child issues to open, owner questions. Verified against live issues on 15 Dec 2026 |
| `examples/variants/*.html` | Full source of the gallery and all ten variants (single self-contained HTML files, open in a browser) |
| `examples/conductor-ux-demo.html` | Full source of the round-1 concept demo |
| `review/decision-mapping-review.json` | Raw reader, plan and verifier output behind LANDING-PLAN.md |

Related docs one level up: [`../README.md`](../README.md) (round-1 concept),
[`../NEXT-STEPS.md`](../NEXT-STEPS.md) (code map before the prototype),
[`../PROTOTYPE.md`](../PROTOTYPE.md) (prototype branch guide),
[`../prototype-patches/`](../prototype-patches/) (one patch per slice plus
review findings).

## Contents

1. [The idea](#the-idea)
2. [Owner decisions so far](#owner-decisions-so-far)
3. [The examples](#the-examples)
4. [How the variants become installable looks and views](#how-the-variants-become-installable-looks-and-views)
5. [The runnable prototype branch](#the-runnable-prototype-branch)
6. [Security fixes branch](#security-fixes-branch)
7. [Getting the decisions into the work](#getting-the-decisions-into-the-work)
8. [Open questions](#open-questions)
9. [Rules that bind every option](#rules-that-bind-every-option)

## The idea

Chat stops being a destination and becomes a context-aware agent bar on every
screen. People come to **Know** (research), **Do** (goals, to-dos, decisions)
and **Make** (documents, decks, video). **Home** is a set of spaces: what the
user pins stays put, and the agent (called Sorrel in the mocks) fills only the
spaces left empty, saying why and offering "Not this".

Every to-do the agent creates carries a tier set by the policy gate, never by
the agent: **acts alone** (logged, undoable where it truly is), **needs
approval** (queued with its wait age), **urgent** (only for a real deadline).
After three similar approvals the agent may offer a standing approval, opt-in
and revocable, never for irreversible effects.

## Owner decisions so far

All from the 15 Dec 2026 design session. "Decision" here means the owner said
it; it is not yet recorded in an ADR or issue.

| # | Decision |
|---|---|
| 1 | **Modes are presets.** Home / Know / Do / Make are default worksurfaces. Users or projects can customise, delete, rearrange, keep only some, and add Write, Build or custom widgets. |
| 2 | **Pin and fill.** On Home the user pins what they want; the agent fills empty spaces only, with a stated reason and "Not this". Pins never move. |
| 3 | **Canvas is a mode, tabs are the default.** A zoomable canvas is an optional overview that locks into an ordinary page when you open something. People who dislike canvases keep plain tabs/pages; the choice is remembered per person. |
| 4 | **Timelines use real dates only.** Items sit on a time axis only at their actual due date; undated work sits apart (the "siding") until someone gives it a date. Review needs real completion dates. |
| 5 | **Installable layers, not whole themes.** The variants split into a Look (colour, type, density), a Frame (sidebar or phone tabs), a View (layout of one space, chosen per space) and Assist (large type, plain words, confirm each step). Looks and views are installable. |
| 6 | **Per-space default views.** Home: generative front page (03), Today list (07) as the calm alternative. To-dos and Build: board (10). Decisions: card stack on a phone, list on desktop. Goals, planning and review: timeline river (04). Know: list or grid. Write/Make: the editor. |
| 7 | **Normal first, voice last.** Calm, friendly, best-practice designs come first; voice-native control is the least important exploration. |
| 8 | **No generic AI look.** No purple gradients, glow orbs or glass everywhere (the round-1 "ambient glass" variant was rejected as looking AI-made). Nothing may overlap or overflow. |

## The examples

All are single HTML files in `examples/`, scripted data only, no backend.
Shared product model: a small plant and pottery business (Rooted Craft Co),
five places (Home, Know, Do, Make, Log), the agent Sorrel, four actors (you,
Sorrel, policy gate, system), three tiers, wait ages everywhere, honest undo.

| File | What it is | Owner read | Best fit |
|---|---|---|---|
| `examples/variants/index.html` | Gallery: shared model, what changed, live previews, Open buttons | | |
| `examples/variants/06-calm-sidebar.html` | Warm paper, serif titles, left sidebar, Sorrel panel on the right, Getting started checklist, six Home spaces (pinned / Sorrel picked), Pages or Canvas switch | Reviewed, liked | Sidebar frame + warm look |
| `examples/variants/07-today-list.html` | One calm ordered list of what needs you now (Things-like) | Reviewed, liked | Today list view (Home alternative, Do) |
| `examples/variants/08-guided-plain.html` | Ink on cream, large type, short walkthrough, plain confirms; map canvas optional | Reviewed | Assist setting |
| `examples/variants/09-mobile-cards.html` | Phone-first, bottom tabs, swipeable decision cards | Reviewed | Phone frame + decision stack |
| `examples/variants/10-team-board.html` | Goals as rows, work moves left to right; canvas locks into a goal page | Reviewed, "works best for to-do and build" | Board view (to-dos, Build) |
| `examples/variants/01-spatial-canvas.html` | Light whiteboard canvas that teaches itself; Tabs option | Liked the idea, didn't know how to use it (round 1); rebuilt self-teaching | Canvas mode |
| `examples/variants/03-generative-ui.html` | Newsprint front page laid out by the agent around today | "Works great for a home page" | Home view |
| `examples/variants/04-timeline-river.html` | Transit-map timeline by real due dates, undated siding | "For planning and reviewing work" | Goals plan/review view |
| `examples/variants/05-calm-focus.html` | Linen and ink, one thing at a time (replaces rejected ambient glass) | Not yet reviewed | Focus mode |
| `examples/variants/02-voice-first.html` | Voice-native control: speak, and the UI brings forward what you need | Least important | Experiment |
| `examples/conductor-ux-demo.html` | Round-1 concept demo: agent bar, Home spaces, Know, Do accordion, Decide threads, Make editor, Log | Basis for all of the above | |

**Checks run on the variants (15 Dec 2026):** an automated overlap, clipping
and horizontal-overflow check over every variant and the gallery at 1440x900,
1024x768, 768x1024 and 390x844, light and dark: clean once the first-run tour
is dismissed (the only hits were the tour dialog over its scrim and
screen-reader-only text). Each variant was also reviewed by a design pass.
**Not checked:** pinch zoom on real devices; a real microphone in 02 (the
published artifact cannot use one, so it falls back to typing); canvas
previews are hard to read at fit-all zoom.

## How the variants become installable looks and views

| Layer | What | Chosen | Installable | Comes from |
|---|---|---|---|---|
| Look | Colour, type, density tokens | Per person | Yes, token packs | 06's warm paper, 05's linen, 08's ink on cream |
| Frame | Sidebar, phone bottom tabs | Per device | Built in, a few | 06 (sidebar), 09 (phone) |
| View | Layout of one space | **Per space** | Yes, view packs | 03 front page, 07 list, 09 stack, 10 board, 04 timeline, 01 canvas |
| Assist | Large type, plain words, confirm every step, walkthroughs | Per person, over anything | A setting | 08 |

**What already exists:**

- `packages/hive-conductor/frontend/src/themes/workspace-tokens.css` and
  `src/lib/appearance.ts` already split light/dark (`data-scheme`) from a
  per-workspace persona theme (`data-theme`: greenhouse, slate, studio).
  Installable looks extend that list.
- `packages/maistro-core/src/maistro/extensions/` already has governed
  installs: publisher identity, signatures, install records, quarantine,
  domain packs (`packs.py`) and declarative UI extension components
  (`ui.py`, M9-F2 / #967) that carry data only, bind an allowlist of canonical
  fields (`BINDABLE_FIELDS`) and act only through a closed set of server
  routes (`GOVERNED_ROUTES`).

**Gaps before a board, list or card-stack view pack can ship:**

- `BINDABLE_FIELDS` covers workspace, goal, graph, run, node_run, attempt and
  artifact, but **not to-dos (backlog items) or decisions/approvals**.
- `GOVERNED_ROUTES` holds only `cancel_run`, `answer_hitl`, `cancel_hitl` and
  `start_task`: nothing to move a to-do's status or approve/deny a decision.
  The module says widening it is a reviewed core change, which is right.
- Board columns must map to canonical statuses; free-form Trello columns would
  infer status, which the presentation law forbids.
- Every view must show tier, wait age, actor and pinned-vs-picked; a view pack
  that cannot should be refused at install.
- Timeline review needs real completion dates on to-dos and goals (runs have
  `finished_at`; to-dos and goals were not checked).

## The runnable prototype branch

`concept/workspace-ux-prototype`, commit `2085cae8` (170 files) plus
`cabe94db` (the variants). It builds the round-1 concept into
`packages/hive-conductor` as one option: worksurface tabs with personal
layouts over a shared baseline, agent picks with reasons and "Not this", a Do
page, server-computed tier pills with wait ages, standing approvals (flag off),
an Activity log with honest revoke, Know folders, readable goal titles and
agent goal proposals, typed agent-bar context, Make edits on the existing
version model, and a proposed editor-substrate ADR. Full guide:
[PROTOTYPE.md](PROTOTYPE.md). One patch per slice:
[prototype-patches/](prototype-patches/), cut against `develop` at `91c7118a`.

**Dormant on purpose:** the agent cannot act (Workspaces chat runs with model
tools off), so proposals and picks appear only when seeded; source chips need a
tool-using chat path; context chips are recorded but not yet in the prompt;
standing approvals are offered but not enforced; "Not this" is Workspace-wide
and not read by the agent.

**Assumed, not decided:** layouts personal over a publishable baseline;
knowledge folders Workspace-scoped and stored in the app; the hive-conductor
backlog is the to-do list with a server-stamped origin; tier computed
server-side; standing approval after 3 consecutive approvals, flag-gated.

**Test status:** hive-conductor backend 5566 passed, 14 failed (13 are the
backup-restore drill using GNU `date -d` on macOS, 1 an existing test-order
dependency in `test_persistence_health.py`; none from the prototype), 124
skipped. maistro-core capabilities, conformance and runs plus maistro-design:
3496 passed, 465 skipped, 0 failed. Frontend build and lint pass; generated API
types were regenerated. No Playwright run; nothing tested end to end in a
browser.

**Known gaps** (details in `prototype-patches/review-findings/`): legacy flat
layout endpoints and Know's "Pin on Home" still write the shared Home layout;
project-scope Do/Make presets read Workspace-wide data; standing approvals need
a security review before the flag is ever on; rejected Make drafts can seed the
next suggestion; Playwright specs and CI ledgers not updated.

## Security fixes branch

`fix/chat-prompt-authority-dock-session`, commit `ba995a57` on `91c7118a`, in
worktree `Worktrees/Project-mAIstro/security-fixes`. Not pushed. Real bugs,
worth landing whichever option wins:

- The server prompt is authoritative: caller roles are normalised, only
  user/assistant/tool pass through, system/developer/unknown roles are demoted
  into an `<app_supplied_context>` block; Warden scans the assembled list; a
  turn with no user message is refused with 422.
- The dock session is found by kind instead of title, with a bounded legacy
  migration.
- No personal name hard-coded in the knowledge prompt or its tests.

## Getting the decisions into the work

Full, verified plan: [LANDING-PLAN.md](LANDING-PLAN.md). In short:

1. **Re-check against `origin/develop`.** This branch is cut from `91c7118a`;
   develop is six commits ahead, including ADR-121326-2861 (Workshop core
   protocols: `Worksurface`, `WorkspaceTemplate`, `ExtensionManifest.ui`
   views) and #2881 (hive-conductor core.host / core.shell split). The
   prototype patches will not apply cleanly any more; treat them as reference.
2. **Owner rulings first** (11 questions in LANDING-PLAN.md), above all: are
   the presets seeded views inside Home (#2549 AC-2/AC-4, #2806, #2557 nav
   lines currently forbid them), and may a Look carry type and density
   (ADR-091626-ba4f §3 allows only five colour tokens).
3. **One ADR** for the decisions (WS-D1..D7), relating to ADR-121326-2861,
   ba4f, b51e and e626, plus a **separate narrow record** for widening
   `extensions/ui.py`.
4. **Comment on or amend open issues** under parent epic **#1046**: #2549,
   #2806, #2557, #1048, #2807, #2828, #2866, #2862, #2274, #2808, #804/#805,
   #2555, with pointers on #2860 and #2612.
5. **Open child issues** only where nothing covers the work: ui.py bindings
   for to-dos and decisions, canonical to-do model with dates, server-computed
   tier, first-party default views, Goals timeline, Assist; post-v1.0 Look and
   view packs (parent #937) and the overview.
6. **Update ROADMAP/BACKLOG rows** conductor-403/405/406 (fix their stale
   links) rather than adding parallel rows.
7. **Land the security fixes** branch as its own PR (check overlap with #2907
   first).

Nothing has been posted to GitHub, no ADR has been written, and no branch has
been pushed.

## Open questions

See the list at the end of [LANDING-PLAN.md](LANDING-PLAN.md#open-questions-for-the-owner).
From the round-1 concept, still open: where the tier decision lives and what
inputs it gets; how a goal links to a knowledge folder without copying; the
weighting contract between the agent bar and the visible screen; which editor
to embed per media type; where per-agent chat history lives; the intent guess
must be overridable and come from a real classifier; every agent pick needs a
real ranking signal behind its stated reason.

## Rules that bind every option

- **Presentation law** (`docs/ui/ui-options-catalog-20261130.md`): the UI
  projects canonical state and never produces it; statuses are never inferred;
  every wait shows its age. The concept HTML files cheat on all of these with
  scripted data; the product must not.
- The policy gate sets tiers, never the agent. Urgent is rare and needs a real
  deadline. Undo is offered only where it truly works.
- Agent picks always say why and stay visibly separate from pins.
- 12px type floor and the four actor colours from the Workspace tokens.
- No overlap or overflow at 390, 768, 1024 and 1440 widths, light and dark.
- Never start the app dev server from automation; tests must not need it.
