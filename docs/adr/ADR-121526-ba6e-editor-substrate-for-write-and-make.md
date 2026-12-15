---
id: ADR-121526-ba6e
title: "Editor substrate for Write (long-form prose) and Make (visual)"
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-15
history:
  - status: Proposed
    date: 2026-12-15
    reason: Decision record requested by the 2026-12-15 UX concept build order (step 15, decision 5) before any Write or Make editor build; drafted for owner ratification, nothing is implemented by it
substrate: []
implements: []
related:
  - maistro-engine#ADR-041
  - maistro-engine#ADR-061
  - maistro-engine#ADR-062326-702b
  - maistro-engine#ADR-091626-ba4f
  - maistro-engine#ADR-120326-b51e
supersedes: []
blocks: []
blocked-by: []
contracts: []
tests: []
layer: UserClient
owners:
  - '@BlakeMatthews-dev'
---

# ADR-121526-ba6e: Editor substrate for Write (long-form prose) and Make (visual)

**Status: Proposed.** This record compares options and recommends one. It
implements nothing and authorizes no build. Ratification is the owner's.

## Context

The UX concept approved for discussion on 2026-12-15 (`docs/ui/concepts/README.md`
and `docs/ui/concepts/NEXT-STEPS.md` on the `ui-design-exploration` branch) adds two
worksurfaces that need a real editor:

- **Write**: long-form prose (briefs, reports, chapters).
- **Make**: visual artifacts (fixed pages such as posters and cards, decks, and
  later video).

The concept borrows behavior, not code, from editors people already like: a toolbar
that follows the selection, the selection becoming context for the agent, one panel
pattern per tool, and agent edits shown in place as suggestions to accept or reject.
NEXT-STEPS lists "which editor library for Write, and does Make build on the layer
editor or the contentEditable one" as an open decision and says Write needs a
decision record before any build. This is that record.

### What exists today (read from the code on 2026-12-15)

- **No editor library.** `packages/hive-conductor/frontend/package.json` depends on
  React 19, React Router, lucide-react and fonts only.
- **Two visual editors with different models.**
  - `pages/FixedPageEditor.tsx` is a **layer editor**: an ordered list of
    `Layer { id, name, text, x, y, width, height, color, background }` on a
    960x540 page, rendered as DOM, with keyboard reordering and a status line.
    Layer ids are generated (`layer-<random>`), so it already has stable addresses.
  - `pages/FixedPageArtifactEditor.tsx` and `pages/DeckBuilder.tsx` edit
    **sanitized HTML in place with `contentEditable`**. Paste and drop pass through
    the sanitizer. There is no transaction model, no position mapping and no stable
    address below "the slide".
  - Neither saves the artwork to the server. `DesignStudio.tsx` persists fixed-page
    artifacts to `localStorage`; the layer editor's "Save project" saves project
    metadata only.
- **One sanitizer boundary.** `frontend/src/lib/visualArtifactRenderer.tsx` owns
  the only allowlist for model-authored HTML/SVG (#768); `lib/deckSanitizer.ts`
  re-exports it so Deck cannot fork it. The HTML allowlist has no `a`, `img`,
  `ins`, `del` or `mark`, and no `href`/`src` attributes (the code calls the
  missing `href`/`src` allowlist deliberate, with a second defensive check).
  The attribute allowlist is `aria-hidden, aria-label, class, dir, id, role, style,
  title`; **`data-*` attributes are stripped**. `AppShell.tsx` keeps Deck Builder
  out of navigation (M0 containment for #311) until model-authored HTML has a
  canonical sanitizer/structured renderer.
- **A version model with no caller.** `packages/maistro-design/src/maistro_design/versions.py`
  (#780) is an append-only lineage of `ArtifactVersion`s with `ChangeOrigin`
  (`human` | `agent`), `ChangeKind` (`generation`, `manual_edit`, `refinement`,
  `fork`), `VersionState` (`draft` → `accepted` | `rejected`), and `ArtifactLock`
  scopes including `region`, which protects "a stable component address within a
  version". Addresses are dotted strings, and `covers_address` treats
  `characters` as covering `characters.joe-smith` and the reverse. An agent edit
  inside a region-locked lineage that declares no addresses is refused, because it
  cannot prove it misses the locked region. There is no HTTP surface yet.
- **Video is already an external slot.** `maistro_design/types.py` defines
  `RenderSlot.VIDEO = "renderer.video"` (HTML to MP4), and `renderers.py` says only
  reflowable-web and video are "truly external"; fixed page and deck are native.
- **Konva is already in the repo, in the book-maker POC only.**
  `packages/maistro-canvas/frontend/package.json` uses `konva` and `react-konva`
  for `CanvasViewport.jsx`, with the scene graph from ADR-041.
- **Binding constraints.** The presentation law in
  `docs/ui/ui-options-catalog-20261130.md` section 2: the UI projects canonical
  state and never produces it, never infers statuses, and every wait carries an
  age. The Workspace tokens (`frontend/src/themes/workspace-tokens.css`, ADR-091626-ba4f)
  give four actor colors (`--actor-human`, `--actor-agent`, `--actor-gate`,
  `--actor-system`) with soft variants, and undo tokens that nothing uses yet. The
  repository is Apache-2.0.

### Requirements from the concept

| # | Requirement | What it means for the substrate |
|---|---|---|
| R1 | **Selection as AI context** | The editor can name the current selection as canonical addresses (plus a bounded excerpt for display). The server reads the content by address from the canonical version and does not trust a client excerpt. Carried on the typed context of #2809 (build-order step 5). |
| R2 | **Inline suggestion marks with accept/reject** | Agent edits show in place as insertions and deletions, attributed to the agent actor, accepted or rejected one at a time or all at once. Color is never the only cue. |
| R3 | **Stable addresses** | Every block (Write) and layer (Make) has an id that survives reload, reorder and concurrent edits, and maps directly onto `versions.py` region addresses and locks. Runtime-only keys do not qualify. |
| R4 | **Versioning via `maistro_design/versions.py`** | One version model for both editors. Save writes a version, never `localStorage`. An agent edit lands as an `agent` draft version; the human decision produces the accepted state. No second artifact store (ADR-062326-702b, #780). |
| R5 | **One sanitizer boundary** | Model-authored and pasted HTML still pass through `visualArtifactRenderer` exactly once. Any editor schema may be narrower than that allowlist and never wider. Adding `a`, `img`, `ins`, `del` or `mark` is a separate, security-reviewed change to that one file. |
| R6 | **Accessibility** | Keyboard-complete editing and toolbars, screen-reader-readable content and suggestion marks, IME support, 12px floor and actor colors from the tokens. |
| R7 | **Licence** | Compatible with Apache-2.0 distribution, with no paid tier in the critical path. |
| R8 | **Bundle** | The shell does not pay for the editors. Editors load on their own route chunk. |
| R9 | **Collaboration readiness** | Real-time multi-person editing is not a v1 requirement, but the choice must not rule it out. |

## Options

### Licence and size data

Licences and versions are from `npm view` on 2026-12-15. Sizes are from the
bundlephobia API on the same day: the minified and gzipped size of each package
**as a whole, dependencies included, without tree-shaking**. They are a rough
ranking, not what our Vite build will ship. Packages that share dependencies
(TipTap on ProseMirror, react-konva on react-reconciler) are counted more than
once. **Measure in the real build before relying on any number below.**

| Package | Version | Licence | Min | Gzip |
|---|---|---|---|---|
| `prosemirror-model` | 1.25.13 | MIT | 46 KB | 15 KB |
| `prosemirror-state` | 1.4.4 | MIT | 64 KB | 19 KB |
| `prosemirror-view` | 1.44.4 | MIT | 184 KB | 57 KB |
| `@tiptap/core` | 3.35.2 | MIT | 121 KB | 37 KB |
| `@tiptap/react` | 3.35.2 | MIT | 29 KB | 9 KB |
| `lexical` | 0.54.0 | MIT | 228 KB | 72 KB |
| `@lexical/react` | 0.54.0 | MIT | not returned | not returned |
| `slate` | 0.147.8 | MIT | 125 KB | 32 KB |
| `slate-react` | 0.147.9 | MIT | 88 KB | 26 KB |
| `konva` | 10.14.0 | MIT | 189 KB | 57 KB |
| `react-konva` | 19.3.2 | MIT | 143 KB | 45 KB |
| `yjs` (collaboration, later) | 13.6.33 | MIT | 94 KB | 28 KB |

Other licences checked: `@tiptap/extension-unique-id`, `-link`, `-image` and
`-collaboration` 3.35.2 are MIT on public npm. `@hocuspocus/server` 4.10.0,
`y-prosemirror` 1.3.7, `@lexical/yjs` 0.54.0, `@slate-yjs/core` 1.1.1,
`prosemirror-changeset` 2.4.7 and `@handlewithcare/prosemirror-suggest-changes`
0.1.8 are MIT. `remotion` and `@remotion/player` 4.0.550 report
"SEE LICENSE IN LICENSE.md" (not an OSI licence; see Video).

MIT is permissive and compatible with distributing an Apache-2.0 product,
provided the notices are kept. The licence risk is not the open-source cores but
**commercial add-ons**: TipTap's Pro/Cloud extensions and hosted services are paid
and are excluded by this record. Whether a given TipTap feature is open source or
Pro changes over time, so the check is per package at adoption time, not once.

### Write (long-form prose)

**A. ProseMirror, used through TipTap's open-source core.** A schema-defined
document (JSON), transactions made of invertible steps with position mapping,
marks and decorations as separate concepts.
- R1: selections are positions that map through every transaction; a block id
  plus offsets gives a durable address.
- R2: the strongest fit. Suggestions can be real marks (`insertion`/`deletion`
  carrying a suggestion id, origin and Run id) or decorations computed from a diff
  between the accepted parent and an agent draft. `prosemirror-changeset` (MIT,
  mature) computes such diffs; `@handlewithcare/prosemirror-suggest-changes` (MIT,
  0.1.x, young) implements suggest-mode and is worth evaluating, not depending on
  blindly.
- R3: `@tiptap/extension-unique-id` (MIT) stamps persistent block ids.
- R5: the schema is a second, narrower allowlist (`parseDOM` keeps only what the
  schema defines), so pasted HTML goes sanitizer, then schema.
- R6: content is a real `contentEditable` DOM, so screen readers and IMEs see
  native text. Toolbars, menus and suggestion controls are ours to make
  accessible; TipTap ships them unstyled or not at all.
- R9: `y-prosemirror` and TipTap's MIT collaboration extension with Hocuspocus are
  the most-used Yjs binding.
- Cost: TipTap's abstraction plus ProseMirror is the steepest learning curve of
  the three libraries, and the most care is needed to stay off Pro extensions.

**B. Lexical (Meta).** A node tree with its own reconciler and an "editor state"
model.
- Strengths: MIT, accessibility stated as a design goal, a solid React binding,
  `@lexical/yjs` for collaboration.
- Weaknesses for us: still 0.x (0.54.0) with ongoing API changes; node keys are
  runtime-only, so R3 needs our own persistent id on every node; there is no
  established suggestion/track-changes package, so R2 is built from scratch;
  whole-package size is the largest of the prose options.

**C. Slate.** A schema-less framework over a JSON tree.
- Strengths: MIT, very flexible, simple data model, `@slate-yjs/core` exists.
- Weaknesses: 0.x for many years (0.147); historically weaker on Android and IME
  input; no schema means our own normalization has to enforce R5; R2 and R3 are
  built from scratch.

**D. Plain `contentEditable` (what DeckBuilder does today).**
- Strengths: no dependency, nothing to learn.
- Weaknesses: browser behavior differs per engine, `document.execCommand` is
  deprecated, there are no transactions or position mapping, so suggestions,
  durable selection addresses and undo cannot be built reliably. It satisfies none
  of R1 to R3 without writing an editor framework ourselves.

### Make (visual)

**E. Extend the existing layer editor (`FixedPageEditor.tsx`).** Structured JSON
layers with ids and geometry, rendered as DOM.
- R1/R3: a layer id is the address (`page.<layer-id>`, and for rich text inside a
  layer `page.<layer-id>.<block-id>`); this matches `versions.py` region locks
  directly.
- R2: an agent edit is a draft version; the diff is per layer (added, removed,
  moved, restyled, text changed) and can be shown as an outlined "suggested" layer
  with accept/reject, with text changes inside a layer rendered by the Write
  editor's suggestion marks.
- R5: the canonical document is JSON, not HTML, so model output is validated
  against a layer schema; HTML exists only as an export rendered through the one
  sanitizer.
- R6: DOM layers can be focusable, named and moved by keyboard, which the editor
  already does in part.
- Cost: freeform geometry, snapping, grouping and image handling are ours to
  build; DOM rendering will not scale to very large or image-heavy scenes.

**F. Keep editing sanitized HTML with `contentEditable`
(`FixedPageArtifactEditor.tsx`, `DeckBuilder.tsx`).**
- Strengths: already built, and the model already emits HTML.
- Weaknesses: the same problems as option D, plus no address below the page, so
  region locks and per-element suggestions cannot be expressed. Canonical state
  would be free HTML whose allowlist would have to grow (R5) to cover images and
  links.

**G. Konva (`konva` + `react-konva`), as in the maistro-canvas POC.**
- Strengths: MIT, fast 2D canvas with hit testing, transforms and layers; proven
  in the book-maker POC with ADR-041's scene graph; good for image compositing.
- Weaknesses: a `<canvas>` is invisible to assistive technology, so R6 needs a
  parallel accessible DOM for every node, and text editing needs an HTML overlay
  anyway. It adds the largest Make dependency (both packages together, including
  react-reconciler), and it creates a second rendering path beside the sanitized
  HTML export used by the native fixed-page and deck slots.

### Video

Building a timeline editor (multi-track, trimming, transitions, audio, preview
scrubbing, encoding) is a product on its own and far outside v1. The engine
already treats video as an external render slot (`RenderSlot.VIDEO`,
`renderer.video`, HTML to MP4) behind the renderer registry. Remotion, the obvious
React option, is under its own licence (npm reports "SEE LICENSE IN LICENSE.md"),
which requires a paid company licence for some organizations; it is not an
Apache-compatible dependency without legal review.

## Decision (proposed)

1. **Write uses ProseMirror, through TipTap's MIT open-source packages only**
   (option A). No TipTap Pro, Cloud or hosted AI extension is a dependency. If a
   needed feature exists only in Pro, we write it on ProseMirror.
2. **Make extends the layer editor** (option E) as the one visual model for fixed
   pages, and decks become an ordered list of fixed pages in the same model. Text
   layers embed the Write editor for rich text, so suggestion marks, selection
   context and addresses work the same way in both. The `contentEditable` HTML
   editors (option F) are retired once the layer model covers their modes; they
   stay as they are until then, without new features. **Konva (option G) is not
   adopted in hive-conductor for v1**; it stays in the maistro-canvas book-maker POC,
   and can be reconsidered for image-heavy compositing behind the same layer JSON.
3. **The canonical document is schema-validated JSON in a `versions.py` lineage,
   not HTML.** Write stores the ProseMirror document JSON; Make stores layer JSON.
   The server validates it on write. Saving creates a `human` / `manual_edit`
   version; agent output creates an `agent` draft (`generation` or `refinement`).
   `localStorage` stops being a save path. Exposing `versions.py` over HTTP is
   build-order step 14 and is a prerequisite.
4. **Addresses are dotted ids that map onto `versions.py` region addresses**:
   `doc.<block-id>` for Write, `page.<page-id>.<layer-id>[.<block-id>]` for Make.
   Ids are persistent (stored in the document), never runtime keys. An agent edit
   declares the addresses it touches, which is what lets region locks refuse it.
5. **Selection as context** sends `{lineage_id, version, addresses[], excerpt}` on
   the typed agent-turn context (#2809, build-order step 5). The excerpt is for the
   context chip only; the server resolves addresses against the canonical version
   and echoes what it used.
6. **Suggestions are a projection of version state.** The UI renders the diff
   between the accepted parent and the agent draft as suggestion marks (Write) or
   suggested layers (Make), styled with `--actor-agent` / `--actor-agent-soft` plus
   a non-color cue (underline or strike pattern, an accessible name such as
   "Suggested insertion by the agent", and keyboard accept/reject). Accept all and
   reject all map to `VersionState` on the draft. The client never invents a
   suggestion state the server did not record.
7. **The sanitizer stays the single boundary.** Model-authored and pasted HTML
   goes through `visualArtifactRenderer` exactly once and then the editor schema,
   which may only be narrower. Editors render from JSON with the schema's
   serializer, not by injecting stored HTML. Links and images are added, when
   needed, by a separate security-reviewed change to that allowlist (for example
   `a` with an `https`/`mailto` scheme allowlist and forced `rel`, `img` limited to
   our own artifact asset URLs). Suggestion marks do not need `ins`/`del`/`mark` in
   the allowlist, because they live in the editor's JSON and rendering, not in
   sanitized HTML; exporting tracked changes as HTML would need that change.
8. **Editors are lazy-loaded** on their own route chunks so the shell bundle does
   not grow, and the real chunk sizes are measured in the Vite build before
   adoption.
9. **Video: integrate, do not build, for v1.** Video is produced by an external
   `renderer.video` provider through the renderer registry. Each result is a
   version in the same lineage model, previewed with a native `<video>` element.
   Changes are made by regenerating with guidance or by handing off to an external
   editor through a connector. No timeline editor and no Remotion dependency in
   v1.

## Consequences

### Positive

- One document, address and version model across Write, Make and (as rendered
  output) video, so selection context, region locks, suggestions and the Log
  share one implementation.
- Agent edits become reviewable drafts with origin and Run provenance from
  `versions.py`, which is what the concept's accept/reject and the presentation
  law both require.
- The sanitizer remains the single trust boundary; JSON as canonical state removes
  the pressure to keep widening the HTML allowlist and is the "structured
  renderer" that `AppShell.tsx` names as the condition for un-hiding Deck Builder.
- Every dependency is MIT; the collaboration path (`y-prosemirror`, Yjs) stays
  open without choosing it now.
- No canvas element in v1 means content stays in the accessibility tree.

### Negative / Trade-offs

- ProseMirror has the steepest learning curve of the prose options, and staying
  off TipTap Pro needs a per-package licence check at every adoption.
- Suggest-mode is ours to build and test (with `prosemirror-changeset` and
  possibly `@handlewithcare/prosemirror-suggest-changes`), including the hard
  cases: overlapping suggestions, a human editing inside a pending suggestion,
  and partial accepts.
- The layer editor needs real work (geometry handles, snapping, grouping, images,
  pages) before it can replace the HTML editors, and DOM rendering limits very
  large or image-heavy scenes.
- Existing model-authored HTML artifacts and prompts must be migrated or converted
  to layer JSON; the generator has to emit structured output.
- Video editing in v1 is limited to regenerate or hand off.

### Neutral

- Konva stays where it is (book-maker POC) and is not removed.
- Bundle sizes in this record are unverified for our build; they rank options but
  do not decide them.
- Nothing here changes the backend policy, Sentinel or approval paths; sharing an
  artifact still goes through Decide as the concept describes.

## Open questions

1. **Partial accept.** When a person accepts some suggestions in an agent draft and
   rejects others, is the result a new `human` version built from the accepted
   parent plus the accepted hunks, with the agent draft marked `rejected`? Or does
   `versions.py` need a per-hunk decision record?
2. **Suggestion source of truth.** Are suggestions computed on read (diff of
   parent and draft), or stored as marks inside the draft document? Computing them
   keeps one truth; storing them survives later edits to the parent better.
3. **Human edits inside a pending suggestion.** Does that fork a new human version
   from the draft, or is it blocked until the suggestion is decided?
4. **Address granularity for locks.** Are region locks block-level only, or can a
   lock name a range inside a block? Ranges move as text changes.
5. **Write and Make storage.** Does a Write document use the same `DesignOutput`
   content shape inside `ArtifactVersion` (a new `fmt`, for example
   `prosemirror+json`), or does prose need its own artifact kind in ADR-062326-702b's
   container hierarchy?
6. **Sanitizer extension.** Who owns, and which review signs off, adding `a` and
   `img` (and possibly `ins`/`del`/`mark` for export) to `visualArtifactRenderer`?
   Which URL schemes and asset origins are allowed?
7. **Deck migration.** Do existing HTML decks convert to layer JSON automatically,
   or are they read-only until regenerated?
8. **Accessibility verification.** Which screen readers and browsers (NVDA, JAWS,
   VoiceOver, TalkBack) and which IMEs must a spike pass before the choice is
   ratified?
9. **Collaboration.** Is real-time multi-person editing a v1.x goal? If so, how do
   Yjs updates relate to the append-only version lineage (snapshot to a version on
   save, or on every idle period)?
10. **Video integration target.** Which external renderer or editor fills
    `renderer.video` first, and does a hand-off to an external editor round-trip
    the result back into a version?
11. **Bundle budget.** What size budget does the Write and Make route chunk have,
    and does the measured build meet it?

## Before ratification

A short spike (no product code merged) should confirm, in the real Vite build:
the lazy-loaded TipTap chunk size; persistent block ids surviving reload and
paste; a suggestion mark round-trip (agent draft, diff, accept one, reject one)
against an in-memory `versions.py` store; and a screen reader reading a suggestion
and its controls. Konva and Lexical are fallbacks if the spike fails on size or
accessibility.
