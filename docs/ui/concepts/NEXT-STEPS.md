# From concept to code: what exists and a build order

**Kind:** exploration notes, 2026-12-15. Seven read-only passes over the code
(shell, Do, Decide and trust, Know, agent bar, Make/Write, plans), each followed
by a checker that re-opened the cited files. Nothing was run or changed. Line
numbers are from this worktree's base and will drift.

Paths are under `packages/hive-conductor/` unless they start with `maistro`.

## The short version

The backend is well ahead of the screens. Most of what the concept needs on
Home, Decide and trust already exists server-side and is simply not shown. Know
and Make are the opposite: the screens exist in name, and the model underneath
does not.

## What already exists

| Concept idea | What is there | Where |
|---|---|---|
| Pinned slots, agent fills the rest | Enforced server-side: an agent write that touches a pinned region is rejected whole | `backend/services/home_layouts.py` (compose path, `PinnedRegionWriteError`) |
| "Sorrel picked, here is why" | Adaptive candidates each carry an `explain` string; regions have a `reason` field | `backend/routes/home.py`, `services/home_projections.py` |
| "Not this" | Durable dismissals, counted | `POST /home/adaptive/dismiss`; no screen calls it |
| Widgets you can add, move, resize, pin | Shared composition runtime, 10 modules, revision-checked | `services/home_layouts.py`, `services/composition_modules.py`, `frontend/src/components/CompositionRenderer.tsx` |
| Persistent agent | `WorkspaceAgentDock`, mounted once in `AppShell.tsx`, one durable session | `frontend/src/components/WorkspaceAgentDock.tsx` |
| Decide queue | Attention projection, HITL routes, stacked decisions (#2901), a decision stream (#2828 work) | `backend/services/attention.py`, `routes/hitl.py`, `maistro/fleet_comms/decision_stream.py` |
| Tiers | A six-step Sentinel ladder, a three-way policy verdict with an approval window, and a reversibility label per tool | `maistro/security/sentinel`, `maistro/tools/reversibility.py` |
| Earned trust | RLPHD model in core; a working precedent in RSI promotion review, where human approve/deny updates the weights | `maistro/security/sentinel/rlphd.py`, `maistro_rsi/promotion_review.py` |
| "Three in a row, then offer" | Ships today for landing pages | `backend/services/workspace_preferences.py` (`LEARNED_STREAK_MIN = 3`) |
| Accept or reject an agent edit | Version model with draft/accepted/rejected, human vs agent origin, region locks | `maistro_design/versions.py` (no HTTP surface, no caller) |
| Sources for Know | Web search returns structured citations, scanned by the gate | `backend/services/chat_completion.py` (dropped before the client) |
| Undo and wait-age grammar | Tokens reserved for three undo outcomes and stale ages | `frontend/src/themes/workspace-tokens.css` (nothing uses them) |

## What is missing

- **Worksurfaces.** A composition is one flat list per Home or per Project.
  There is no named view with its own id, title and order, so "Know / Do / Make
  as presets you can delete or rearrange" has nothing to attach to. #2806
  specifies this and is not started.
- **Personal layouts.** Home's layout and its dismissals are shared by every
  workspace member. The decision on record is "personal by default, optional
  project baseline"; the store was never changed.
- **Client context.** The dock sends workspace and session only. No view,
  visible panels, selection or project id. The server would also drop extra
  fields. Chat tools are off on the Workspaces path, so the bar can talk but
  not act.
- **Intent.** No Know/Do/Make intent anywhere. The core classifier is not on
  the Workspaces chat path. #2809 forbids a keyword router, so the demo's regex
  cannot ship.
- **Know.** No knowledge folder, no user "save to knowledge", no brief, no
  file or retrieval routes. `KnowledgeBase.tsx` is a profile and prompt editor
  slated for deletion.
- **Do.** Goals are read-only over HTTP and can only be created by finishing a
  chat interview. No user-owned versus agent-proposed state. There are three
  different backlog item models, and the one the UI edits has no agent write
  path. Goals have no title, only a hex id.
- **Tier as one thing.** The inputs are spread over two policy decision points
  and both approval producers write a constant `tier="policy"`. Production
  policy is nearly empty.
- **Decide details.** No ages shown on Attention rows (the projection does not
  return the timestamps), no per-decision Q&A.
- **Undo.** Reversible tools must name a compensator; nothing ever runs one.
- **Make and Write.** No editor library, no suggestion marks, no selection
  context, no video timeline, no prose editor. "Save" in the two existing
  editors does not save the artwork (browser-local only). The sanitizer allows
  no images or links.

## Build order

**Step 1. Show what the backend already knows (days each, no decisions).**
1. Home: require a reason on every agent pick, show it, and wire "Not this".
   Note the candidates are per item, not per widget, so this is a little more
   than a button.
2. Decide: return paused-at and deadline in the Attention projection and show
   ages on every row.
3. Chat: pass citations through the tool-result frame and show source chips.
4. Goals: a readable title in place of the hex id.

**Step 2. The spine (about a week each).**
5. Typed context on every agent turn: view, visible and folded panels,
   selection, project id. Server records it and echoes what it used, which is
   what the context chips display. This is #2809's shape; the chips are the
   concept's addition.
6. Mount the composition renderer in `ProjectHost` (the frontend half lives in
   open PR #2881).
7. A read-only Do page: Goals, To-do and Decide side by side with
   cross-highlight, built on what the three pages already fetch.

**Step 3. Needs decisions first.**
8. Named views in the composition store, with Home/Know/Do/Make as a seeded
   preset, and personal layouts over a shared baseline (#2806).
9. Knowledge folder as a workspace or project resource, "save to folder" from a
   source chip, then the live goal link.
10. Agent-proposed goals as proposals through the existing commit boundary,
    and honest origin on to-dos.
11. One server-computed display tier on Attention items.

**Step 4. The ambitious part.**
12. Earned trust: a read-only offer first, then an audited opt-in backed by
    RLPHD and a standing-rule store.
13. Undo v0: revoke an approval that has not executed; label everything else
    honestly.
14. Make: expose the version model over HTTP, make the editors save to it, and
    land agent edits as a draft with accept/reject.
15. Write: a decision record on the prose editor before any build.

## Decisions needed

1. Are layouts personal, with a project baseline? (On record as yes; not built.)
2. Where does a knowledge folder live, and is it workspace or project scoped?
   Today's memory store is per user.
3. Which backlog model is the to-do list? There are three.
4. How do the three concept tiers map onto the Sentinel ladder and the policy
   verdict, and which inputs count (reversibility, external effect, sensitivity)?
5. Which editor library for Write, and does Make build on the layer editor or
   the contentEditable one? There are two today.

## Found in passing

- `frontend/src/pages/KnowledgeBase.tsx` hard-codes a person's first name into
  the system prompt it sends for every user.
- The chat route defers to a client-supplied system message, so a caller can
  replace the server prompt on the "contained" chat surface.
- The gate scans the raw messages before server context is added, so anything
  the server injects later (folder content, widget data) would be unscanned.
- The dock finds its session by title equality; a user chat with the same
  title would be adopted as the dock's session.

These came from reading, not from a test, and want a proper security look.

## Corrections to the concept README

- `pages/WorkspaceHome.tsx` does not exist; Workspace Home is `pages/Home.tsx`.
- "The policy gate sets the tier" is loose. `security/gate.py` is input
  scanning. The tier decision belongs to Sentinel and the capability policy.
- "Trust" already names provider trust tiers (`security/trust.py`, t0 to t4).
  The earned-trust feature needs a different word in code.
