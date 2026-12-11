# Frontend Accessibility Standards

Status: active for `packages/hive-conductor/frontend` and
`packages/maistro-canvas/frontend`.

These are product floors, not a claim that WCAG defines a universal minimum
font size. They make the supported UI usable before a browser journey reaches
an individual component.

## Floors

- **Viewports:** responsive behavior is supported from 320 CSS px through
  desktop widths. The 320px layout must not require horizontal scrolling for
  ordinary forms or navigation.
- **Typography:** body text is `1rem` (16px); secondary or metadata text is at
  least `0.75rem` (12px) — the same floor the Workspace design tokens declare
  (`--text-xs` / `--text-floor`). Text may scale to 200% without clipping or
  loss of function. The source gate rejects numeric text declarations below
  12px.
- **Controls:** buttons, inputs, selects, textareas, and explicit button roles
  have a minimum 44px block dimension. Compact icon controls also provide a
  persistent accessible name.
- **Contrast:** normal text is at least 4.5:1, large text at least 3:1, and
  UI components/focus indicators at least 3:1 against adjacent colors. New
  palette work must be checked with axe's `color-contrast` rule; contrast
  exclusions are not permitted in new journeys.
- **Focus:** every keyboard-focusable control has a visible `:focus-visible`
  indicator with a 2px outline and 3px offset. Focus is not removed merely for
  visual polish.
- **Semantics:** use native buttons, links, labels, headings, and landmark
  elements. A non-native interactive element requires keyboard activation,
  focusability, and an appropriate role.

## Gates

Both frontend workspaces use `eslint-plugin-jsx-a11y`,
`eslint-plugin-no-unsanitized`, and the React dangerous-HTML rule. Existing
warning debt is recorded per file/rule in each workspace's
`accessibility-baseline.json`, owned by `frontend-platform`, and expires
2026-12-31. `scripts/lint-frontend.mjs` fails when any warning group grows or
when a decrease is not recorded in the baseline. After fixing warnings, run
`npm run lint -- --write-baseline` in that workspace and review/commit the
reduced counts in the same PR; CI never rewrites them. This prevents later
PRs from reusing a cleared allowance. Counts are per file/rule, not individual
finding identities: replacing a warning within the same group still requires
code review.

Raw HTML has one reviewed Conductor boundary: the #768 trust boundary in
`packages/hive-conductor/frontend/src/lib/visualArtifactRenderer.tsx`. Its three
sinks (`SanitizedVisualArtifact`, `writeSanitizedVisualArtifact`,
`createSanitizedVisualArtifactFragment`) all pass untrusted markup through the
two-pass allowlist sanitizer before any DOM insertion and document the trust
decision at each site; `visual-artifact-boundary.spec.ts` fails any second
boundary, and the source gate fails any sink outside the boundary. The legacy
`deckSanitizer` API is a thin delegate to the same boundary. Product UI must
render untrusted text as React text nodes instead.

The CI workflow runs the source floor gate, both ESLint ratchets, component
build/tests, and the representative Playwright suite. Browser journeys use
axe in `packages/hive-conductor/tests/e2e/`; new journeys must leave
`color-contrast` enabled.
