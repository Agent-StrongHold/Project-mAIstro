# Route / entry-point inventory (#1417, Project-first rework by #2862)

> **Owner direction (2026-12-28):** [Core, server and Workshop](../../../docs/architecture/CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. Use this inventory as checklist input.

Reconciles the registered SPA route table with the entry points that reach
each destination, per the clarified scope of
[#1417](https://github.com/Agent-StrongHold/Project-mAIstro/issues/1417).
Recorded at implementation commit `auto-1417` (base `b0912ce590d51bcfe4944da57770575e50ae2e8a`).

**#2862 rework (ADR-120326-b51e):** primary navigation is Project-first.
The permanent rail carries only what passes the issue's "nearly every user
needs this" test — Workspace Home and the account utilities — plus whatever
a package manifest contributes. Every subsystem destination lost its
permanent nav row; its deep-link route stays registered (decision 7:
migration is inventory-first, deletion-last — no route purge) until its
#2274 retirement row burns, and its contextual entry is the module's
composition widget inside a Project (`frontend/src/components/
ProjectComposition.tsx`) or on Home. `tests/e2e/navigation-coverage.spec.ts`
enforces both halves.

Sources of truth:

- Routes: `frontend/src/App.tsx` (the only `Route` registration site).
- Entry points: `frontend/src/components/AppShell.tsx` (`fullNav`, rendered as
  both the desktop icon rail and the narrow-screen drawer), the drawer user
  chip, and contextual links inside pages.
- Dispositions: [WORKSPACE-CUTOVER-PLAN.md](../../../docs/architecture/WORKSPACE-CUTOVER-PLAN.md)
  §5 retirement ledger and §9 v1.0 stakeholder amendments; [ROADMAP.md](../../../ROADMAP.md);
  page-shape authority deferred to [ADR-120326-b51e](../../../docs/adr/ADR-120326-b51e-project-first-workspace-composition.md).

## Change made by #1417

Six retained shipped surfaces had no entry point anywhere in the app
(`/schedules`, `/messages`, `/quotas`, `/containers`, `/cli`, `/audit`). They
received `fullNav` entries under #1417. **#1049 MERGE** later removed Messages
and Optimizer from primary nav and redirects `/messages`, `/optimizer`, and
`/optimization-inbox` to `/attention` so bookmarks cannot revive the deleted
MessageBoard / OptimizationInbox modules. The remaining legacy pages scheduled
for replacement by Workspace projections stay URL-only with their owning
issues.

## Permanent primary navigation (Project-first, #2862)

3 destinations, each reachable from both the desktop icon rail and the
narrow-screen drawer, asserted by `tests/e2e/navigation-coverage.spec.ts`:

| Route | Surface | Nav label | Disposition | Owner |
|---|---|---|---|---|
| `/home` | Home | Home | KEEP — default landing; the Workspace-wide composition projection surface | #1048 |
| `/credentials` | Credentials | Credentials | KEEP — account utility; scope-correct surface sits outside any one Project | #58 |
| `/settings` | Settings | Settings | KEEP — account utility | #1050 (M3-E) |

## Subsystem surfaces: deep-link routes, no permanent nav row (#2862)

These keep their registered route (decision 7: no route purge) but hold no
permanent navigation entry: their contextual entry is the module's
composition widget inside a Project or on Home, and their #2274 row burns
after the replacement proof lands. Each must still render at its URL and
never appear in the rail (asserted by `navigation-coverage.spec.ts`):

| Route | Surface | Contextual entry (Project-first) | Replacement owner |
|---|---|---|---|
| `/chat` | Chat (standalone page) | Conversation dock (persistent, shell-level) + chat-sessions widget | #1822/#2556 |
| `/goals` | Goals | goal-list / goal-card widgets + inspection hosts | #2553/#2554 (#65) |
| `/attention` | Attention | attention-inbox widget | #2554 (#1049) |
| `/approvals` | Approvals | Needs-you/approvals widget; action resolves the canonical governed action | #2553 (#2278) |
| `/design-studio` | Design Studio | design-surface widget; editor host invocation | #95, #286, #773 |
| `/dags` | DAG Builder | Graph editor as contextual editor host | #2554 (#65/#1036) |
| `/dag-runs` | DAG Runs | run-list / run-card widgets + run inspector | #2554 (#65/#1036) |
| `/schedules` | Schedules (scoped `schedules.write`) | Schedule widget + editor host | #2555 (#92) |
| `/backlog` | Backlog | backlog-list / backlog-card widgets | #2555 (#82) |
| `/capabilities` | Capabilities | Capability inspector/dialog from a Project | #2555 (#2273) |
| `/quotas` | Quotas & Stats | Usage read-only widget where authorized | #718 (M3) |
| `/rsi` | RSI (scoped `rsi.execute`) | Run-inspection widgets over canonical RSI Runs | #51/#50 (M4/M5) |
| `/containers` | Containers (scoped `containers.control`) | Operator utility widgets/inspector where scope allows | #382 |
| `/cli` | CLI | Operator utility widgets/inspector where scope allows | #292 |
| `/audit` | Audit Log | Audit utility entry from the Workspace surface | P0.4 (§5) |

The scoped rows (`/schedules`, `/containers`, `/rsi`) render their page only
for a principal the authorization policy lets act on the surface; the
navigation-coverage walk covers them under the admin account and asserts
their absence from both chrome modes for the daily user.

## Canonical surfaces with a contextual or parent entry (no primary nav row)

| Route | Surface | Entry point | Disposition | Owner |
|---|---|---|---|---|
| `/profile` | Profile | Drawer user chip (`NavLink` on the signed-in username) | PROJECT → settings service | #1050 |
| `/decks` | Deck Builder | Embedded editor inside Design Studio (deck mode → "Open Deck editor"); the standalone route is the deep link to the same editor | KEEP (own lane) | #286, #773, #95 |
| `/w/:workspaceId/p/:projectId` | Project host (canonical Project tabs) | The Workspace toolbar's Project tab strip, shared deep links, and #1050 recent-return restore — deliberately no global capability rail; the host resolves the pair against the canonical Project store or refuses | KEEP | #2553 (M3-E) |

## Intentionally URL-only surfaces (documented exception)

These render at their route but get no navigation entry, because §9 replaces
or hides them and this issue may not promote or retire them:

| Route | Surface | Rationale for staying unlinked | Owner |
|---|---|---|---|
| `/memory` | Memory | Legacy surface replaced by user model / Workspace memory CRUD widgets once #2555 lands | #776, #1047, #2555 |
| `/evolution` | Evolution Engine | Hidden for v1.0 per §9 ("DELETE/HIDE v1.0, restore v1.2"); route retirement itself is out of #1417's scope | #2275 (v1.2 restore; #51 Evolve impl) |

`tests/e2e/navigation-coverage.spec.ts` asserts both halves of this contract:
these routes still render (they are not deleted) and the shell renders no nav
link for them.

## Deleted legacy surfaces (#2273, #2274) — redirect only or removed

| Former route | Former surface | Disposition |
|---|---|---|
| `/dashboard` | Dashboard ("Live Operations") | **DELETE** (#2274 / PR #2460) — page module removed; `Navigate` to `/home` (replace) |
| `/agents` | Agents ("The Hive") | **DELETE** (#2273) — page module removed; `Navigate` to `/capabilities` (replace); must not revive `Agents.tsx` |
| `/mcp` | MCP / Integrations | **DELETE** (#2273) — same; must not revive `MCP.tsx` |
| `/skills` | Skills | **DELETE** (#2273) — same; must not revive `Skills.tsx` |
| `/topology` | Topology | **DELETE** (#2273) — same; must not revive `Topology.tsx` |
| `/missions` | Missions | **DELETE** (#2274 / #82 MERGE) — page module removed; `Navigate` to `/backlog` (replace); must not revive `Missions.tsx` |
| `/work-items` | Jira drafts (WorkItems) | **DELETE** (#2274 / #82 MERGE) — page module + `WorkItemDraftModal` removed; `Navigate` to `/backlog` (replace); must not revive `WorkItems.tsx` |
| `/knowledge` | KnowledgeBase ("Inner Temple") | **DELETE** (#2274 / #776 / #1047) — page module removed; `Navigate` to `/profile` (replace); must not revive `KnowledgeBase.tsx` |
| `/docs` (SPA) | Legacy static Docs page | **RETIRE** (#2274) — SPA route + `Docs.tsx` removed; backend FastAPI `/docs` Swagger UI remains |

`navigation-coverage.spec.ts` and `workspace-capabilities-shell.spec.ts` assert
these URLs land on Capabilities with the Capabilities heading rendered, and
that legacy nav labels stay absent. #2862: Capabilities itself is URL-only,
so no rail entry claims the destination either.

## Hidden for v1.0 (no shipped route; restore later)

| Former route | Surface | Disposition | Restore |
|---|---|---|---|
| `/evolution` | Evolution Engine | **HIDE v1.0** (#2275 / `conductor-411`): unregistered from `App.tsx`; page module retained in-tree; no nav entry; no stub claiming availability | **v1.2** — Evolve product surface owner remains #51 |

`navigation-coverage.spec.ts` asserts `/evolution` does not present the Evolution
Engine heading and that no Evolution nav link exists.

## Aliases, redirects, default routes

One canonical entry per destination; no duplicate menu items.

| Route | Resolves to | Kind |
|---|---|---|
| `/` | `/home` (index `Navigate replace`; #1048) | default-route redirect |
| `/messages` | `/attention` (#1049 MERGE: MessageBoard deleted) | cutover redirect |
| `/optimizer` | `/attention` (#1049 MERGE: OptimizationInbox deleted) | cutover redirect |
| `/optimization-inbox` | `/attention` (#1049: former #1417 alias now follows Optimizer into Attention) | cutover redirect |
| `/cli/canvas` | `/design-studio` (#95 compatibility redirect; asserted by `tests/e2e/design-studio-truthfulness.spec.ts`) | compatibility redirect |
| `/dashboard` | `/home` (#2274 retirement redirect) | retirement redirect |
| `/agents` | `/capabilities` (#2273 retirement redirect) | retirement redirect |
| `/mcp` | `/capabilities` (#2273 retirement redirect) | retirement redirect |
| `/skills` | `/capabilities` (#2273 retirement redirect) | retirement redirect |
| `/topology` | `/capabilities` (#2273 retirement redirect) | retirement redirect |
| `/missions` | `/backlog` (#2274 / #82 MERGE retirement redirect) | retirement redirect |
| `/work-items` | `/backlog` (#2274 / #82 MERGE retirement redirect) | retirement redirect |
| `/knowledge` | `/profile` (#2274 retirement redirect) | retirement redirect |

## Auth / setup routes (outside the shell)

| Route | Surface | Kind |
|---|---|---|
| `/setup` | Setup wizard | auth/installer (KEEP) |
| — | Login | rendered by `AuthGuard` when unauthenticated (KEEP) |

## Permission contract check

Reading the retained #1417 pages is authenticated-only: no `GET` under
`/v1/schedules`, `/v1/quotas`, `/v1/containers`, `/v1/cli` or `/v1/audit`
carries a permission, so every authenticated principal can load every
surface. `/v1/messages` and `/v1/optimizer` remain as canonical owners
projected into Attention (#1049); their SPA pages are gone. Mutations stay
scope-gated in `backend/middleware/auth.py` (`_PROTECTED_OPS`): schedules
take `schedules.write`, containers take `containers.control`, audit writes
take `audit.write` (the app writes audit entries in-process, so the page
itself is read-only for a principal without it).

The shell therefore mirrors the mutation scope on exactly the two entries
whose pages are wall-to-wall gated forms — Schedules (`schedules.write`) and
Containers (`containers.control`) — via `visibleNav` in `AppShell.tsx`: the
setup wizard's daily user is provisioned with only `dags.write`
(`routes/setup.py` `_DEFAULT_DAILY_USER_PERMISSIONS`), and without the filter
it would land on screens where every control 403s. `visibleNav` reproduces
`principal_has_permission`'s shape: admin sees every entry; a non-admin sees
an entry when the session holds the scope's base grant (elevation for the
mutation itself is the existing `/v1/auth/elevate` flow). Full
Principal-aware navigation, including per-entry elevated-state awareness,
remains the #1048 navigation work — hiding a link substitutes for nothing:
backend authorization is unchanged, and no entry exists for a surface a
principal class cannot reach. The message-board, quota, CLI and audit entries
carry no scope because their surfaces' reads (and the CLI proxy) are
authenticated-only.

`tests/e2e/navigation-coverage.spec.ts` exercises both principal states: the
daily user walks every unscoped entry and asserts the two scoped rows are
absent from both the rail and the drawer; the admin account (every
permission, per `principal_has_permission`) walks the two scoped rows from
both chrome modes.

## Verification

- `tests/e2e/navigation-coverage.spec.ts` — every nav row above is reached
  from the rail (desktop, keyboard activation) and the drawer (narrow
  viewport, keyboard activation + dismissal) by a principal that may see it:
  the daily user walks the unscoped rows, the admin account walks the
  `schedules.write`/`containers.control` rows (see the permission contract
  above); each landing leaves exactly one active rail entry carrying the
  destination's accessible name; back/forward returns canonical surfaces; the
  aliases/redirects (including #2273 capability retirement URLs) resolve to
  their canonical destination; remaining URL-only rows render while staying
  unlinked; Evolution stays hidden.
- `tests/e2e/design-studio-truthfulness.spec.ts` — `/cli/canvas` compatibility
  redirect preserved.
