# Landing plan: getting the UX decisions into the work

**Produced 15 Dec 2026.** Five readers mapped the owner decisions onto open
issues, ADRs and specs. A synthesizer drafted the plan and an adversarial
verifier checked it. The verifier found 11 claims wrong and confirmed 14. This
file is the **corrected** plan. Raw outputs are in [review/](review/).

> **Re-check against `origin/develop` before acting.** The concept branch is
> cut from `91c7118a`. `develop` has since moved six commits ahead (154 files):
> #2859 design reference, #2874 Workshop core protocols (adds
> ADR-121326-2861), #2911 Run inspection, #2907 security, #2881 the
> hive-conductor core.host / core.shell split. Issue states change daily.
> Nothing here has been posted to GitHub.

## Decision labels

The ADR and issues use **WS-D1..WS-D7**, because #2612 already uses D1–D9.

| Label | Decision (owner, 15 Dec 2026) |
|---|---|
| WS-D1 | **Layers.** Variants become installable layers, not whole themes. **Look** sets colour, type and density. **Frame** is the sidebar or phone tabs; it is per device, built in, and there are only a few. **View** is the layout of one space; it is chosen per space and is installable. **Assist** means large type, plain words, confirming each step and walkthroughs; it is a per-person setting over anything. |
| WS-D2 | **Per-space default views.** Home: generative front page, with Today list as the alternative. To-dos and Build: stage board. Decisions: card stack on phone, list on desktop. Goals plan/review: timeline. Know: list/grid, never a board. Write/Make: the editor. |
| WS-D3 | **View rules.** Views are declarative and bind only allowlisted canonical fields. They act only through governed routes. Every view shows tier, wait age, actor and pinned-vs-agent-picked. Board columns are canonical statuses only. |
| WS-D4 | **Pin and fill.** The user pins. The agent fills only empty spaces, says why, and offers "Not this". Pins never move. |
| WS-D5 | **Overview.** An optional zoomable overview locks into an ordinary page. Tabs/pages are the default. The choice is remembered per person. |
| WS-D6 | **Real dates.** The timeline places work only at real due dates. Undated work goes on a siding. Review uses real completion dates. |
| WS-D7 | **Presets.** Home/Know/Do/Make are default worksurfaces. People can customise, delete or rearrange them, and add Write, Build or custom ones. |

## What already owns what (read these first)

| Thing | Owner on develop | Note |
|---|---|---|
| Parent epic | **#1046** (adaptive Workspace, Attention) | #2860 Workshop is a **child** epic ("Parent epic: #1046"). #1048, #2806, #2807, #2808, #2828, #2549 and #2557 are direct children of #1046. |
| Worksurface/view entity | **#2806 AC1** + **ADR-121326-2861** (Accepted; `maistro.workshop.model.Worksurface`, `WorkspaceTemplate.worksurfaces/layout_defaults`) | Do **not** add a third definition in SPEC-120326-b51f, which is only Proposed. #2806 AC2 already makes publishing a baseline a separate authorized action, with layouts personal by default. |
| Presets as data | **#2866** pattern schema / `WorkspaceTemplate` | Ship Home/Know/Do/Make as the default template/pattern. |
| Package-declared views | **#2861** `ExtensionManifest.ui` with `ManifestWidget` / `ManifestView` (merged WIP in #2874) | Draw the post-v1.0 boundary for "installable" against #2861, not only the closed #943. **Naming clash:** code already uses "view" for ManifestView (a whole surface). |
| New representations | #2861 WidgetRegistry + composition module registry | Today `REPRESENTATIONS=('compact',)` (`composition_modules.py:45`, `composition.ts:69`). |
| Token authority | ADR-091626-ba4f bundled workspace tokens (`packages/maistro-design/.../bundled/workspace/tokens.css`) | `hive-conductor/frontend/src/themes/workspace-tokens.css` only *consumes* them. ba4f §3/AC-5 lets a persona rebind only five colour tokens. #2859 (merged) is a starting point for shell CSS and geometry, not the token authority; that tension needs its own ruling. |
| Home pins and agent fill | **#1048** | Already: pins are immune and the agent fills only unpinned space. **Fragile:** #1048 is marked "ready to close, landed elsewhere". Confirm with the owner, and put the deltas on #2806/#2807 too. |
| Home priorities | #2807 | AC2 separates "Dismiss" from "Less like this". |
| Decision stream | #2828 | AC-5 (worksurface) and AC-6 (no second inbox). The FleetComms stream versus the services.attention/HITL split must be resolved. |
| Editor view | **#2555** (extract editors/inspectors) | The editor-library decision has no home on develop. ADR-121526-ba6e exists only on the concept branch, so it must not be cited. |
| Goal dates | #804 epic, **#805** (Goal reconciliation) | The core goal model has `deadline_at` / `completed_at`. The Workspaces HTTP surface does not project them. |
| UI extensions contract | `maistro.extensions.ui` (#967, closed) | Approve/deny **already exists** as `answer_hitl` / `cancel_hitl`, bridged to the DurableApproval ApprovalStore. That needs binding fields plus revision/reason, not new intents. Nothing binds `backlog_item`. |
| Post-v1.0 packs | **#937** (open M9 initiative) | Not #2860, and not the closed #943. |

## Order of work

1. **Owner rulings first.** These block everything else; see [Open questions](#open-questions-for-the-owner).
2. **One ADR** for WS-D1..D7, scaffolded with `/adr`: *Workspace presentation layers (Look / Frame / View / Assist) and per-space default views.*
   - Relates to ADR-121326-2861, ADR-091626-ba4f, ADR-120326-b51e and ADR-081226-e626. It supersedes nothing.
   - It must amend ba4f §3/AC-5 if a Look carries type or density. Any such variation stays inside the a11y floors: body text at least 16px, controls at least 44px.
   - It must reconcile b51e decision 1: presets are views inside a host, not primary navigation.
   - It only *partly* answers e626's deferred "persona-driven surface configuration".
   - e626 also records removing a Simple/Power density control. Assist is close to that, so say why it differs: it is per person, not per Persona, and it is accessibility rather than a feature tier.
   - Don't use "mode" (e626 reserves it for light/dark and authorization) or "canvas" (already taken). Map actors to ba4f's human / agent / gate / system.
   - The owner must accept it before the issues cite it (citation gate #374).
3. **A separate narrow record** for the ui.py widening. ui.py itself calls that a reviewed core change, so it needs its own review.
4. **Issue edits.** These are comments or amended text on open issues, listed below.
5. **New child issues** only where nothing open covers the work, listed below.
6. **ROADMAP/BACKLOG.**
   - Update the existing rows conductor-403 (Home, #1048), conductor-405 (Attention) and conductor-406 (Backlog) rather than adding parallel rows. Fix their stale links to the closed #1049 and #82.
   - Put the post-v1.0 items in ROADMAP's existing deferred line (around line 78).
   - The owner's 15 Dec priority is a dogfood vertical slice first. Pins (WS-D4) and decision and to-do actions (WS-D3) are on that path. Look packs and the overview are not.

## Edits to existing open issues

| Issue | Edit |
|---|---|
| #2549 | Owner ruling on **AC-2** ("no capability-per-tab rail") **and AC-4** ("no fixed module bundle"). WS-D7 presets are seeded, deletable views inside Home. Project hosts start empty until project-scoped projections exist. The prototype showed Workspace-wide data in Project presets, which breaks presentation law. Hosts that never saved a layout must not suddenly gain presets. |
| #2806 | Amend the "No unrequested starter modules" tablist line to match the ruling. Note that its view entity (AC1) now also serves Home, not only Projects. Name who may publish the shared baseline, and whether the default "home" view can be deleted. |
| #2557 | Amend checkbox 1 (nav gate). Add Frame (desktop sidebar, phone tabs) and Assist-on to the visual matrix, limited to defaults plus one variant per axis. Add a trust-field presence check on every view and rejection of non-canonical board columns. Keep hostile view-pack manifest tests *out* of the v1.0 gate. |
| #1046 | Pointer comment: WS-D1..D7, the ADR, and which children own what. |
| #2860 | Pointer only. Its Owner decisions list covers the core/shell boundary, widget registry and patterns. Don't stretch it to seven UX decisions. |
| #2612 | Pointer comment: the round-2 product-UX choices are WS-D1..D7. |
| #1048 | Front page as the Home default, Today list as the alternative. Every agent pick shows a reason. "Not this" is wired to the dismiss route, and dismissals become personal and read by the agent; today they are Workspace-shared and unread. Legacy flat layout endpoints and the chat compose tool still write the shared layout. |
| #2807 | The Eisenhower Home widget and the Decisions stack/list share one Attention projection. Say whether "Not this" records Dismiss, "Less like this" or both. Show unknown as unknown, not as low. |
| #2828 | The WS-D2 Decisions view is the AC-5 worksurface, and the AC-6 no-second-inbox rule applies. A swipe never approves or dismisses on its own. Keyboard and screen-reader paths are equivalent. Stacked decisions (#2901) need approve-prefix and cascade on a card. Resolve FleetComms versus attention/HITL first. |
| #2866 | The pattern schema names a default view per worksurface kind plus its allowed alternatives. Home/Know/Do/Make is the default pattern. Pinned regions are never agent-movable. Order of precedence: pattern default, then space default, then the user's choice. |
| #2862 / #2881 | Frame and the Look/Assist runtime are shell concerns, built-in Frames only. Frame must not become a second router (#2806). Keep this off #2862's stalled critical path; #2881 has since merged a core.host / core.shell split, so check current state. |
| #2274 | The Goals and Backlog pages are replaced by the timeline and board views, not by new shell pages (b51e decision 7: inventory first, deletion last). |
| #2808 | If a Build board shows PR state, columns are either canonical Run/backlog statuses **or** clearly labelled provider states, never mixed. #2808 says to show provider truth separately and never infer "resolved" from a merge. |
| #804 / #805 | The Goals timeline needs `deadline_at` / `completed_at` projected over HTTP. `completed_at` comes only from executor/reconciler truth (#805), never from a UI write. |
| #2555 | Owns "Write/Make use the editor view". The editor-library choice needs an issue or ADR on develop. |

## New child issues (nothing open covers them)

The searches hit a rate limit partway, so re-search before opening any of these.

1. **[M3-E][core] Extend `extensions/ui.py` for Workspace views** (parent #2860; see also #2861).
   - **Scope:** add bindable `backlog_item` (id, title, status, priority, goal_id, origin actor, due_at, completed_at) and decision/attention item (id, tier, wait age, deadline, actor, revision) kinds, and add `deadline_at` / `completed_at` to `goal`. Add governed intents for a backlog status transition (canonical statuses only) and for setting a due date. Approve/deny extends the existing `answer_hitl` with revision and reason.
   - **Acceptance:** the anti-drift tests in `test_ui_components.py` and the #967 inventory note are updated. No intent marks a Run or Goal complete, and moving a to-do to "done" is reviewed as completion truth. There is one ApprovalStore authority. Hostile-payload tests are included. extensions imports neither maistro.runs nor maistro.goals.
2. **[M3-E] Pick the canonical to-do model; add `due_at` and a server-stamped `completed_at`** (parent #1046).
   - **Scope:** there are three backlog models today, and #82 is closed.
   - **Acceptance:** the owner decision is recorded. The migration lands. `completed_at` is set only by a canonical transition. The fields are projected. Legacy `work_items.due_date` is mapped or retired.
3. **[M3-E] One server-computed approval tier for every decision** (parent #1046; see also #2828, #2886).
   - **Scope:** both producers write `tier='policy'` today.
   - **Acceptance:** one server function derives the tier. The Attention projection returns tier, paused_at and deadline. There is a test per tier. No client inference.
4. **[M3-E] First-party default views per space** (parent #1046; depends on 1–3).
   - **Scope:** register board, card-stack, list/grid and editor representations through the #2861 WidgetRegistry and the module registry, first-party only.
   - **Acceptance:** trust fields are shown everywhere. Non-canonical columns are rejected at registration. A swipe never approves. Keyboard and screen-reader parity. Each AC maps to a merged SHA, a test path and an owner walkthrough.
5. **[M3-D] Goals timeline: real dates only, undated siding, plan-to-date, review by completion** (parent #804; cite #805).
   - **Acceptance:** nothing is positioned without a real date. Setting a date goes through the governed route. Review plots only server `completed_at`. This is distinct from the #1036 Run waterfall.
6. **[M3-E] Assist: per-person large type, plain words, confirm-each-step, walkthroughs** (parent #1046).
   - **Scope:** a principal-scoped preference, not on the Persona and not in localStorage (#1050 is closed).
   - **Acceptance:** "Confirm" is UI only and never becomes an approval path (b51e decision 2). The a11y review passes. #2557 runs the matrix with Assist on.
7. **[post-v1.0] Look token packs and installable declarative view packs** (parent **#937**).
   - **Scope:** a Look extends the ba4f token authority under the amended §3. View packs are manifest data validated against the allowlists.
   - **Acceptance:** inspectable without importing code. Hostile packs are refused. Trust fields and the canonical-column rule are enforced at install.
8. **[post-v1.0] Zoomable overview over worksurfaces** (parent #1046).
   - **Scope:** renders from the same composition state and locks into a page.
   - **Acceptance:** it is not a second router. It works fully with keyboard and screen reader, and its content stays in the accessibility tree. It respects reduced motion. It is not called "canvas" or "mode".

Also land, from NEXT-STEPS but nowhere on develop yet:
- **Knowledge-folder scope** (Workspace or Project; memory is per user today). This blocks the Know view.
- **Security fixes.** They are already done on branch `fix/chat-prompt-authority-dock-session` (`ba995a57`), which is not pushed. Open a PR or security issue. Check first against #2907, which landed on develop since.

## Open questions for the owner

1. **WS-D7:** are Home/Know/Do/Make seeded views inside Home only, a default WorkspaceTemplate for Projects too, or both? (This is the ruling for #2549 AC-2 and AC-4.)
2. **WS-D1:** may a Look carry type and density (which needs a ba4f amendment), or should it stay colour-only, with density coming from layout inside the a11y floors?
3. Which of the three backlog models is the to-do list?
4. How are approval tiers mapped and computed on the server?
5. Does "Not this" mean Dismiss, "Less like this", or both?
6. Should a per-device Frame choice persist, or stay ephemeral?
7. Does "installable" mean first-party only in v1.0, with third-party packs after v1.0 under #937? And where does the #2861 manifest-views mechanism sit relative to that?
8. Does the generative front page satisfy the b51e decision-6 acceptance reference (`rooted-craft-co.html`), and how do that reference and #2859 relate? Which tokens are the authority, #2859 or ba4f?
9. Who may publish the shared baseline, and can the default "home" view be deleted?
10. Is #1048 still the open owner of Home, or closing?
11. What do we call the overview ("map"?) and the View layer, given that "view" is already taken by ManifestView in code?
