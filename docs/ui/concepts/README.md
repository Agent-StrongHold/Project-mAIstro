# Conductor UX concept art (round 1)

See [NEXT-STEPS.md](NEXT-STEPS.md) for what already exists in the code and a
proposed build order, and [PROTOTYPE.md](PROTOTYPE.md) for the runnable
prototype branch built from it.

**Kind:** design exploration for discussion. This document and the demo implement
nothing and decide nothing in production; they show the direction the owner
approved on 2026-12-15 so that engineering can react to it.

Open [conductor-ux-demo.html](conductor-ux-demo.html) in a browser. It is one
self-contained file with scripted sample data: no backend, no build, no network.
Use **Reset demo** (top right) to start over and **Let 1 hour pass** to watch
Sorrel, the persistent agent, act while you are away.

## The idea in one paragraph

Chat stops being a destination and becomes a context-aware agent bar at the top
of every screen. People come to the product to **Know** (research), to **Do**
(goals, to-dos, decisions), and to **Make** (documents, decks, videos).
**Home** is a set of spaces: anything the user pins stays put, and any space left
open is filled by the agent with what matters most right now.

## What the demo shows

| Area | What to try |
|---|---|
| Agent bar | Type a sentence; the chip guesses Know / Do / Make and can be flipped. The chips below show what the agent is weighting: visible screen high, folded panels medium, the rest low. |
| Home | Six spaces. "Pin here" fixes a card in its space; "Not this" hides a module so the agent offers the next one. |
| Know | A full research thread beside the brief and the knowledge folder. Star any source to save it. "Create goal from this folder" makes a goal that stays linked to the folder. |
| Do | Goals, To-do, Decide as an accordion. Drag the dividers to resize; with all three open, Decide takes the full second row. Click a goal to highlight its linked to-dos and decisions. |
| Decide | Each decision has its own discussion thread ("Why this?", "What if I wait?") before Approve or Deny. |
| Goals and to-dos | The user's goals and the agent's are separate. The agent only proposes goals (dashed, wait for approval). It creates to-dos itself, each with a tier. |
| Tiers | **Acts alone** (logged, undoable), **needs approval** (queued in Decide, age shown), **urgent** (real deadline, raised in the agent bar). The policy gate sets the tier, never the agent. |
| Trust | After three approvals of one kind of action, Sorrel offers to do those on its own. Accepting is logged and undoable. |
| Make | Start screen, then an editor: tool rail, side panel, canvas, pages strip or timeline, contextual toolbar on the selection. Sorrel's edits appear on the page as dashed suggestions to accept or reject. Share creates an approval in Decide. |
| Log | "What happened, and who decided", with actor colors and Undo on reversible actions. |

## Where this lands in the current app

The demo is a concept, but each area has an existing home in
`packages/hive-conductor/frontend/src`:

- Home spaces: `pages/Home.tsx` and `components/CompositionRenderer.tsx`
  (pinned versus adaptive regions already exist in the home layout).
- Do: `pages/Goals.tsx`, `pages/Backlog.tsx`, `pages/WorkItems.tsx`.
- Decide: `pages/Attention.tsx` and `pages/Approvals.tsx` (the HITL queue).
- Know: `pages/KnowledgeBase.tsx` and `pages/Chat.tsx`.
- Make: `pages/DesignStudio.tsx` and `pages/DeckBuilder.tsx` (see the sanitizer
  constraint on model-authored HTML in `AppShell.tsx`).
- Visual language: the Workspace design system in
  `src/themes/workspace-tokens.css` (four actor colors, one accent, 12px floor).

## Modes are presets, not a fixed set (decision)

Home, Know, Do and Make are the **default worksurfaces**, set up for most people.
They are not a fixed navigation. A user, or a project, can delete, rearrange or
customize them, add others (Write, Build, their own widgets), or keep only some
(for example just Do and Build, or Do, Know and a custom set). This matches the
project-composable worksurface direction in the alignment review below. The demo
shows only the default set; the customization itself is not mocked.

## What is not real

- All data and agent behavior is scripted. Tiers, proposals, caps and the trust
  offer are illustrations of the rules, not an implementation of them.
- The Make editor is a mock of the interaction, not a recommendation to build an
  editor. The owner's direction is to study editors people already like. The
  patterns borrowed from Canva's editor are behavioral only: a toolbar that
  follows the selection, the selection becoming context for the AI, one panel
  pattern per tool, and the timeline mirroring the page.
- Dark mode, narrow screens and keyboard paths were only lightly checked.

## Open questions for the devs

1. Where does the tier decision live (Sentinel policy, a new gate type) and what
   inputs does it get (reversibility, cost, external effect, data sensitivity,
   earned trust)?
2. How does a goal link to a knowledge folder live without copying it?
3. What is the weighting contract between the agent bar and the visible screen
   (what does the client send, what does the server decide)?
4. For Make, which editor do we embed or integrate, per media type?
5. Per-agent chat history reachable from the bar, or a page of its own?
6. The intent chip in the demo guesses Know/Do/Make with a regex. In the product
   the guess must be visibly overridable and come from a real classifier.
7. "Sorrel picked" fills Home with no stated reason. Each pick should say why it
   is there, and the ranking needs a real signal behind it.

## Constraints that still bind

The presentation law in `docs/ui/ui-options-catalog-20261130.md` applies: the UI
projects canonical state and never produces it, statuses are never inferred, and
every wait carries an age. The demo cheats on all of these; the product must not.

## Alignment review (from a code and spec read; issue and PR numbers not re-verified here)

**Already matches the code:** the palette, four actor colors, fonts, 12px floor
and dark mode come from `workspace-tokens.css`. Home already has a pinned versus
adaptive region model (`Home.tsx`). Attention, Approvals,
Sentinel gate policies and audit logging exist in the backend. The shell work in
#2881 moves the same way (away from a long tool sidebar, toward a worksurface
shell).

**Where the demo diverges from v1.0 plans:**

- Navigation: the demo has four fixed global modes. #2806 plans project-first
  nested worksurface tabs, and #2807 makes Home a cross-project priority matrix
  beside Attention.
- Agent bar: the demo is a top bar with guessed Know/Do/Make intent and context
  chips. #2809 plans a sticky worksurface-bound composer with consent-gated
  dictation and undoable "bring it here" layout actions.

**Concept only, not wired anywhere yet:** the per-decision Q&A thread; earned-trust
escalation backed by a real Sentinel rule plus audit Undo; live Knowledge folder
to Goal binding; the Make studio (selection toolbar, selection as AI context,
inline accept/reject diffs, four-track timeline).

**Suggested reading for Write and Build:** treat Know, Do, Write, Make and Build
as worksurfaces a Project mounts (per #2806 and `ProjectHost`) rather than as
permanent global tabs, which would crowd the bar. Write would split long-form
prose out of the Make doc mock. Build would sit on the GitHub issue-to-PR flow
(#2808), Run inspection (#1036) and `maistro.builders`.

**Most portable ideas:** context-weighting chips on the #2809 composer; decision
Q&A chips with wait ages; selection-as-context with inline accept/reject diffs
(shared by Write, Make and Build); earned-trust banners backed by Sentinel
policies with reversible Undo.
