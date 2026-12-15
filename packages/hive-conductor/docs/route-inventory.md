# Route / entry-point inventory (#1417)

Reconciles the registered SPA route table with the entry points that reach
each destination, per the clarified scope of
[#1417](https://github.com/Agent-StrongHold/Project-mAIstro/issues/1417).
Recorded at implementation commit `auto-1417` (base `b0912ce590d51bcfe4944da57770575e50ae2e8a`).

Sources of truth:

- Routes: `frontend/src/App.tsx` (the only `Route` registration site).
- Entry points: `frontend/src/components/AppShell.tsx` (`fullNav`, rendered as
  both the desktop icon rail and the narrow-screen drawer), the drawer user
  chip, and contextual links inside pages.
- Dispositions: [WORKSPACE-CUTOVER-PLAN.md](../../../docs/architecture/WORKSPACE-CUTOVER-PLAN.md)
  §5 retirement ledger and §9 v1.0 stakeholder amendments; [ROADMAP.md](../../../ROADMAP.md).

## Change made by #1417

Six retained shipped surfaces had no entry point anywhere in the app
(`/schedules`, `/messages`, `/quotas`, `/containers`, `/cli`, `/audit`). They
received `fullNav` entries under #1417. **#1049 MERGE** later removed Messages
and Optimizer from primary nav and redirects `/messages`, `/optimizer`, and
`/optimization-inbox` to `/attention` so bookmarks cannot revive the deleted
MessageBoard / OptimizationInbox modules. The remaining legacy pages scheduled
for replacement by Workspace projections stay URL-only with their owning
issues.

## Canonical surfaces (primary/grouped navigation entry)

22 destinations, each reachable from both the desktop icon rail and the
narrow-screen drawer (asserted by
`tests/e2e/navigation-coverage.spec.ts`):

| Route | Surface | Nav label | Disposition (cutover plan §5/§9) | Replacement owner |
|---|---|---|---|---|
| `/home` | Home | Home | KEEP / default landing (Workspace Mission Control) | #1048 |
| `/chat` | Chat | Chat | PROJECT → Workspace Agent chat | #1822 (M3-D; foundation #1037 closed) |
| `/dashboard` | Dashboard | **DELETE** — page module removed; `Navigate` to `/home` (replace); must not revive `Dashboard.tsx` | #2274 |
| `/goals` | Goals | Goals | PROJECT → Goal/Run inspection | #65/#1036 |
| `/do` | Do | Do | PROJECT — read-only Goals / To-do / Decide over the Goals, Backlog and Attention reads; actions stay on those pages | concept step 7 (docs/ui/concepts) |
| `/attention` | Attention | Attention | KEEP — Workspace orchestration projection (#1049; MERGE MessageBoard + OptimizationInbox; API requires `dags.write`) | #1049 |
| `/approvals` | Approvals | Approvals | KEEP — Parity P-1 projection over capability + HITL APIs | #2278 |
| `/design-studio` | Design Studio | Design Studio | KEEP / PROJECT v1.0 (blocker) | #95, #286, #773 |
| `/dags` | DAG Builder | DAG Builder | PROJECT → Graph editing over canonical Graph | #65/#1036 |
| `/dag-runs` | DAG Runs | DAG Runs | PROJECT → Goal/Run inspection | #65/#1036, #251 |
| `/schedules` | Schedules | Schedules (shown only with `schedules.write`, below) | PROJECT → canonical `ScheduleStore` | #92 (M3-B) |
| `/missions` | Missions | Missions | MERGE → Workspace backlog (DELETE v1.0) | #82 (M3-C) |
| `/backlog` | Backlog | Backlog | Workspace backlog (canonical) | #82 |
| `/capabilities` | Capabilities | Capabilities | KEEP — unified surface (#2273 / `conductor-407`) | #2273 |
| `/quotas` | Quotas & Stats | Quotas | PROJECT → Invocation usage | #718 (M3) |
| `/knowledge` | KnowledgeBase | Inner Temple | DELETE v1.0 → Workspace/user memory | #776, #1047 (M3-E) |
| `/rsi` | RSI | RSI | PROJECT → Evolve/RSI Run inspection | #51/#50 (M4/M5) |
| `/containers` | Containers | Containers (shown only with `containers.control`, below) | PROJECT v1.0 (retained contract) | #382 |
| `/cli` | CLI | CLI | PROJECT v1.0 (retained contract) | #292 |
| `/credentials` | Credentials | Credentials | PROJECT → credential router consumers | #58 |
| `/audit` | Audit Log | Audit | PROJECT → core audit store | P0.4 (§5) |
| `/settings` | Settings | Settings | PROJECT → settings service | #1050 (M3-E) |

`/schedules`, `/quotas`, `/containers`, `/cli` and `/audit` remain the #1417
additions still on primary nav. `/messages` and `/optimizer` MERGEd into
Attention (#1049); their page modules are deleted and old URLs redirect to
`/attention`. Agents / Topology / Integrations / Skills left primary nav for
Capabilities (#2273) and their page modules are deleted; old URLs redirect
to `/capabilities`.

## Canonical surfaces with a contextual or parent entry (no primary nav row)

| Route | Surface | Entry point | Disposition | Owner |
|---|---|---|---|---|
| `/profile` | Profile | Drawer user chip (`NavLink` on the signed-in username) | PROJECT → settings service | #1050 |
| `/docs` | Documentation | `helpHref="/docs#…"` contextual link rendered by `PageHeader` on most pages (Schedules, Attention, Quotas, Audit, Containers, Missions, Settings, CLI) | RETIRE (M3) | cutover plan §5 |
| `/decks` | Deck Builder | Embedded editor inside Design Studio (deck mode → "Open Deck editor"); the standalone route is the deep link to the same editor | KEEP (own lane) | #286, #773, #95 |
| `/w/:workspaceId/p/:projectId` | Project host (canonical Project tabs) | The Workspace toolbar's Project tab strip, shared deep links, and #1050 recent-return restore — deliberately no global capability rail; the host resolves the pair against the canonical Project store or refuses | KEEP | #2553 (M3-E) |

## Intentionally URL-only surfaces (documented exception)

These render at their route but get no navigation entry, because §9 replaces
or hides them and this issue may not promote or retire them:

| Route | Surface | Rationale for staying unlinked | Owner |
|---|---|---|---|
| `/work-items` | Jira drafts (WorkItems) | Legacy surface MERGEd into the Workspace backlog; permanent promotion would fight the M3-C cutover | #82 (M3-C) |
| `/memory` | Memory | Legacy surface replaced by user model / Workspace memory | #776, #1047 (M3-E) |
| `/evolution` | Evolution Engine | Hidden for v1.0 per §9 ("DELETE/HIDE v1.0, restore v1.2"); route retirement itself is out of #1417's scope | #2275 (v1.2 restore; #51 Evolve impl) |

`tests/e2e/navigation-coverage.spec.ts` asserts both halves of this contract:
these routes still render (they are not deleted) and the shell renders no nav
link for them.

## Deleted capability surfaces (#2273) — redirect only

| Former route | Former surface | Disposition |
|---|---|---|
| `/agents` | Agents ("The Hive") | **DELETE** — page module removed; `Navigate` to `/capabilities` (replace); must not revive `Agents.tsx` |
| `/mcp` | MCP / Integrations | **DELETE** — same; must not revive `MCP.tsx` |
| `/skills` | Skills | **DELETE** — same; must not revive `Skills.tsx` |
| `/topology` | Topology | **DELETE** — same; must not revive `Topology.tsx` |

`navigation-coverage.spec.ts` and `workspace-capabilities-shell.spec.ts` assert
these URLs land on Capabilities with the Capabilities heading active, and that
legacy nav labels stay absent.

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
