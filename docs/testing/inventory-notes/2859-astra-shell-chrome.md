---
inventory-delta:
  packages/core.host/tests/e2e: +0
---

<!-- +0, not +6: this suite's gated count is its pytest node IDs
     (check-suite-inventory.py's recipe collects pytest only); the 6 new
     Playwright tests are invisible to that count, exactly like every other
     Playwright spec in this directory. The delta records that the gated
     pytest count is unchanged. -->

# #2859 — Astra worksurface chrome adaptation (shell UI)

Adapts the approved Astra Worksurface design (the owner's versioned
acceptance reference, `docs/design/reference/worksurface` on
`origin/design/worksurface-reference`, PR #2859) onto the real extracted
shell: geometry, visual tokens, the responsive Home project matrix, the
Project worksurface layout, and the persistent Workshop Agent composer —
as CSS-layer adaptation of the existing components, not a new app.

## What landed

- `packages/core.shell/src/index.css` — Astra shell chrome: ochre focus ring
  (`--astra-focus`, 3px/offset 2px, dark rebind), left-top field bloom as an
  accent mix, 1440px worksurface container with the reference's 3vw gutter,
  glass cards (translucent, radius 20, one long soft shadow, no hover lift),
  Astra control baseline (idle/hover tints, radius 12; #376 44px floor kept),
  worksurface tab pills with primary active state, and the persistent
  composer: the agent dock re-rooted from a floating launcher to a sticky
  bottom bar (blurred glass, radius 22 22 0 0, upward shadow) whose
  launcher is the composer affordance.
- `packages/core.shell/src/App.css` — revived from dead legacy chrome (the
  file was never imported; its Project host rules therefore never applied)
  as the worksurface layer, imported by `App.tsx`: `project-worksurface`
  grid (the reference `.grid`: 1fr + minmax(300px,26%) rail), Home
  composition matrix (`.composition-grid--matrix`, the reference `.pair`,
  2-col collapsing on phones), composition toolbar classes, and the #2553
  Project host styles.
- `CompositionRenderer`, `Home`, `ProjectHost`, `ProjectComposition`,
  `WorkspaceAgentDock` — presentation moves only: region grid to CSS
  classes, worksurface grid wrapping, composer affordance markup. Launcher
  / panel testids, `aria-expanded`, Escape + focus-restore, revision-checked
  layout control writes, permissions and routes all unchanged.

## Why the spec lives in `packages/core.host/tests/e2e`

The shell's own e2e dir (`packages/core.shell/e2e`) is not a gated suite —
it has no RECIPES entry in `scripts/check-suite-inventory.py` and no CI
workflow runs it since the core.host/core.shell cutover. The one CI-gated
UI-spec surface is `packages/core.host/tests/e2e` (ci.yml
`hive-conductor-e2e`, docker-compose), which is also where the adjacent
shell-chrome specs already live (`workspace-agent-dock.spec.ts`,
`workspace-home-shell.spec.ts`, `navigation-coverage.spec.ts`). Placing the
spec there is the task's "scoped UI specs in packages/core.host/tests/e2e"
clause doing its job: the delta is real, gated, and reuses the maintained
session helpers. core.shell-side validation is its build/lint gates
(`npm run build`, `npm run lint` incl. keyboard controls, and
`scripts/check-frontend-accessibility.py`).

## The spec

`astra-shell-chrome.spec.ts` (+6 Playwright tests — not pytest node IDs, see
the front-matter note) asserts the chrome contract as
computed style and live DOM against the real app on the compose stack:
container geometry (1440px, centred, bloom), persistent composer (sticky
bottom, launcher/panel/Escape/focus keyboard contract), the ochre keyboard
ring, card geometry, the serif display register, and the responsive Home
matrix (2 columns desktop, 1 on phones) — reading the workspace the session
owns, with no stubs or seeded fixtures. Domain behavior (pinning,
composition runtime, dock conversation) stays pinned by its existing specs;
none of it is re-asserted.

## Reconciliations (deliberate, documented in the CSS too)

- Reference's 11px tag kicker → 12px: the #376 text floor is a product floor.
- Reference's 950/620px tiers → the app's 900/640px breakpoint family.
- The studio triple-representation (Clips/Preview/Timeline) is the canvas
  package's contribution seam, not shell chrome — not recreated.
- Voice/Live dictation is backlog #2810 — not ported.
- No fourth persona: the reference is the shell's own look, expressed over
  the live token system so greenhouse/slate/studio and light/dark keep
  responding.
