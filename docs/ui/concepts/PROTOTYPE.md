# Workspace UX prototype branch

**Kind:** a concept build, one option for what the Workspaces UI could become.
It is meant to be run and clicked through, then discussed. It is **not** a PR
to merge as-is: nothing here has had production hardening, and several parts
are deliberately dormant (listed below). The app shows a "Prototype" marker so
nobody mistakes a running copy for the product.

Start with the concept: [README.md](README.md) and the clickable mock
[conductor-ux-demo.html](conductor-ux-demo.html). [NEXT-STEPS.md](NEXT-STEPS.md)
maps the concept onto the code as it was before this branch.

## Run it

```bash
cd packages/hive-conductor/backend
uv pip install -r requirements.txt
cp .env.example .env
uvicorn main:app --reload --port 8101
```

```bash
cd packages/hive-conductor/frontend
npm ci
npm run dev
```

The frontend serves on http://localhost:5173 and proxies the API to :8101.

## What to look at

| Area | Where | What the option shows |
|---|---|---|
| Worksurfaces | Home, any Project page | Named views as tabs. New hosts start with Home / Know / Do / Make; add, rename, reorder, delete, reset to shared. Layouts are personal; "Publish as shared" (needs elevation) sets the baseline others fall back to. |
| Agent picks | Home | Every agent-placed widget is labelled "Agent picked" with its reason. "Not this" (on picks bound to a to-do or run) records a dismissal for the item behind it; Home lists what was marked. |
| Do | `/do` | Goals, To-do and Decide side by side, read-only, with draggable dividers. Selecting a goal highlights linked to-dos and decisions where a real link exists. |
| Decide | `/attention`, `/approvals` | Wait ages and deadlines on every row; a server-computed tier pill (acts alone / needs approval / urgent) with "why this tier"; urgent items raise a pill in the toolbar. |
| Standing approvals | `/approvals`, Settings | After 3 approvals in a row of one kind, an offer to let the agent do those on its own. Opting in is recorded, audited and revocable. |
| Activity | `/activity` | "What happened, and who decided", by actor, with ages. Revoke works for an approval whose effect has not run; everything else says honestly that it is logged and cannot be undone. |
| Know | `/know` | Knowledge folders with provenance on each saved item, "Save to folder" on agent replies, links between goals and folders, a folder widget for Home. |
| Goals | `/goals` | Readable titles instead of hex ids. Agent goal proposals appear as dashed sub-items with Accept / Reject; accepting goes through the existing goal interview, never a direct write. To-dos carry a server-stamped origin pill. |
| Agent bar | the dock on every page | Each turn sends typed context (view, project, panels, selection); chips show what was sent. |
| Make | Deck Builder, Design Studio | Edits save to the existing version model. Assistant suggestions land as a draft with per-slide accept / reject, and the selected slide is sent as context. |
| Write | [ADR-121526-ba6e](../../adr/ADR-121526-ba6e-editor-substrate-for-write-and-make.md) | A proposed decision record on the editor substrate for Write and Make. Document only. |

## Dormant on purpose

- **The agent cannot act yet.** Workspaces chat runs with model tools off. The
  new agent tools (compose Home, save to folder, add a to-do, propose a goal)
  exist and are tested, but nothing in the running app calls them. Proposals
  and agent picks only appear if seeded or created through the API.
- **Source chips** need a tool-using chat path, which the live routes do not
  have, so they will not show in normal use.
- **Context chips** show what the client sent; the server records it and does
  not yet put it in the prompt.
- **Standing approvals** are offered and recorded, but enforcement is behind a
  feature flag that is off by default and is never applied to irreversible
  effects.
- **"Not this"** dismissals are shared by the whole Workspace, and the agent
  does not read them yet.

## Decisions this option assumed

These were defaults chosen to build the option, not settled decisions:

1. Layouts are personal by default over a shared, publishable baseline.
2. A knowledge folder is Workspace-scoped (optional project), stored in the app.
3. The to-do list is hive-conductor's backlog; origin is stamped by the server.
4. Tier is computed server-side from the policy verdict, reversibility and real
   deadlines; the agent never sets it.
5. Earned trust is offered after 3 consecutive approvals with no denials, opt-in,
   revocable, flag-gated.

## Test status

Backend (all 306 hive-conductor test files): 5566 passed, 14 failed, 124 skipped.
None of the 14 failures comes from the prototype: 13 are the backup-restore drill
using GNU `date -d` (fails on macOS, expected to pass on Linux CI) and one is an
existing test-order dependency in `test_persistence_health.py`. maistro-core
capabilities, conformance and runs plus maistro-design: 3496 passed, 465 skipped,
0 failed. Frontend build and lint pass. No Playwright run; nothing was run in a
browser end to end.

## Known gaps

Each slice was reviewed. The findings are in
[prototype-patches/review-findings/](prototype-patches/review-findings/), and a
fix pass was deliberately stopped once the goal became "options, not
production". Notable ones for anyone taking an option forward:

- The legacy flat layout endpoints (and the Know page's "Pin on Home") still
  write the shared Home layout, so the personal-layout rule can be bypassed.
- Project-scope Do/Make presets read Workspace-wide data.
- Standing approvals: the opt-in permission and tool-version pinning need a
  security review before the flag is ever turned on.
- Rejected Make drafts can become the base of the next suggestion.
- Playwright specs, generated API types and CI ledgers were not updated.

## Pieces worth keeping regardless

The security fixes in this branch (no hard-coded name in the knowledge prompt,
server prompt is authoritative over client system messages, dock session found
by kind instead of title) fix real bugs in the current app and should go in as
their own small change whichever option is chosen.

## Each slice on its own

[prototype-patches/](prototype-patches/) holds one patch per slice, cut against
`develop` at 91c7118a, so any single option can be applied, demoed or dropped
alone.
