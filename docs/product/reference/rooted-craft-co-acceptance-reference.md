# Rooted Craft Co owner HTML — versioned acceptance reference

**Status:** reference-only acceptance fixture owned by [#2551](https://github.com/Agent-StrongHold/Project-mAIstro/issues/2551) / [ADR-120326-b51e](../../adr/ADR-120326-b51e-project-first-workspace-composition.md).
**Asset:** [`rooted-craft-co.html`](rooted-craft-co.html) — preserved byte-for-byte from the owner's supplied design.
**Pinned identity:** Git blob `edf8f77d2ae44e96f8fb4611ac2eac7be1bdfad3`, SHA-256 `c619b13fe28ae87b65fc87d7078391501d3d254161b18abaaf7a0385498bf05b` (asserted by `tests/test_project_first_workspace_contracts.py::test_owner_html_is_byte_identical_reference`).

The owner design is the visual and interaction reference for Project-first composition. It is **not** replaced by a new template, and it is **not** production UI: it must never be served as an application surface, and nothing in it is trusted as behavior.

## What is fixture-only in the file

The single self-contained page simulates the product with hardcoded demo data and in-page JavaScript. The following are fixtures, not behavior to replicate:

- **Demo persona and sample data.** The actor "Jules / as owner"; the craft-shop domain objects (Etsy listing "Monstera albo", Instagram carousel `ig-3402`, Square reconnection, photo watermarks `IMG_4471`/`IMG_4473`, quilts/stones/frog checklist items) are literal strings in the script section. No real product data exists behind them.
- **Simulated ledger.** `var ledger=58` plus the `bump()` counter — "Ledger verified, N records" is an incremented number, not the canonical effect ledger.
- **Simulated approvals, undo and retry outcomes.** The `approvals` map and the `data-approve`/`data-undo`/`data-retry` handlers synthesize success/refusal text on click, including the honest-refusal demo ("Undo refused honestly, and the refusal is in the ledger"). These demonstrate the *interaction grammar*; real approvals must resolve canonical governed actions and land as canonical Runs.
- **Simulated offline guard.** `offline=false` (declared alongside `var ledger=58`) and `guard()` produce a kept-action toast; there is no network layer at all (`fetch` appears nowhere in the file).
- **Timer-driven UI.** Four `setTimeout` calls animate toasts and transient states; none represents production timing.
- **One `localStorage` write (plus one read)** persists demo checklist state only (`rooted.<checkbox-id>`).
- **External font references.** `fonts.googleapis.com` links for Bricolage Grotesque and JetBrains Mono — production ships the bundled first-party design system (ADR-091626-ba4f) instead; the file is never fetched for production styling.

## What the reference *does* pin

The layout and interaction direction is the accepted design and must survive implementation: contextual greeting/resume, a "Needs you" attention area with inline actions, Goal expansion, suggestions with relevance feedback, persistent Agent status and conversation, a unified actor-attributed timeline, and contextual artifact inspection — all inside one Project-first shell per [PROJECT-FIRST-WORKSPACE-COMPOSITION.md](../../architecture/PROJECT-FIRST-WORKSPACE-COMPOSITION.md).

## Required production evidence (not fixtures)

Production acceptance requires actual canonical state, visual regression, and end-to-end actions — never this file's simulated outcomes:

1. Every widget renders canonical Workspace/Project state through authorized services; sample data, demo personas and the simulated ledger counter never appear.
2. Approvals and undos resolve canonical governed actions and produce canonical Run/evidence records (verify by Run identity, not by toast text).
3. Deterministic production browser fixtures (Playwright per the cutover surface-truth practice) cover the required scenarios listed in the composition contract (compose, pin, two instances of one resource, Project switch, restart/restore, conversation continuity, expand/return, approval→Run, provenance, denied/revoked/foreign, late frames, conflict, offline, desktop/mobile, light/dark, accessibility).
4. Visual regression compares the shipped surface against the reference's layout direction with canonical data — pixel-matching the demo content is explicitly not a goal.
