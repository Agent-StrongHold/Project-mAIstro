---
id: ADR-121326-2865
title: Canvas Layered Page, Character Rig, and Governed Layer Regeneration
repo: maistro-engine
kind: adr
status: Proposed
created: 2026-12-13
substrate:
  - maistro-engine#ADR-041
  - maistro-engine#ADR-040
  - maistro-engine#ADR-044
implements: []
related:
  - maistro-engine#ADR-043
  - maistro-engine#ADR-045
supersedes: []
blocks: []
blocked-by: []
contracts:
  - boundary
  - behavioral
tests:
  - packages/maistro-canvas/tests/test_rig.py
  - packages/maistro-canvas/tests/test_layered_page.py
  - packages/maistro-canvas/tests/test_page_routes.py
layer: Ability
owners:
  - '@BlakeMatthews-dev'
history:
  - status: Proposed
    date: 2026-12-13

---

# ADR-121326-2865: Canvas Layered Page, Character Rig, and Governed Layer Regeneration

## Context

Issue #2865 (M3-E canvas protocols) asks canvas for three protocol
surfaces — `LayeredPage`, `CharacterRig`, and `AssetSheet` — plus
manifest-contributed layer widgets and generation on the governed model
egress with Invocation accounting. ADR-041 already ships the layer
taxonomy (slots, pose geometry, sheets, personalisation) and ADR-044/045
moved layer state to the AssetInstance path over the canonical asset
store. What was missing:

1. No page-level aggregate: z-order + occlusion ordering, per-layer
   history, on-demand compositing, and an export gate existed only as
   scattered responsibilities (plan → render → agent-persisted picks),
   with no single honest "only the flat composite reaches export"
   boundary.
2. Characters had `CharacterPose` (bones) but no rig: no pose library,
   no skeleton binding, no head region / face mask for identity
   protection.
3. Layers carried no per-layer conditioning: IP-adapter references and
   LoRA stacks could not ride a generation request.

## Decision

**Everything rides the canonical stores — no new table, no second
authority.**

- **`CharacterRig`** lives on the character's `AssetDefinition` (`rig`
  field): bind-pose geometry, a named pose library, and a normalised
  `HeadRegion` carrying the identity `face_mask`. A per-instance
  `RigBinding` (rig id, library pose, bone overrides) is the skeleton
  binding. `CharacterRigService` resolves bindings into concrete poses
  (library-validated) and owns the identity guard: a refine whose region
  can alter the head (`full`, `face`, `head`) is refused with
  `IdentityProtectionError` unless the rig carries a face mask — the
  protection exists only when the mask that preserves identity exists.
  Generation-side identity protection stays the AssetSheet conditioning
  (generated once, reused for every render).
- **`LayeredPageService`** composes the page from the two canonical
  stores: page geometry from the `CanvasStore` canvas row, layers from
  the `AssetStore` instances, paint-ordered by occlusion-resolved z.
  `regenerate_layer` regenerates one layer in isolation and appends to
  that layer's append-only history (current = last entry; rollback is a
  re-append). `composite` renders the flat image on demand;
  `export_snapshot` is the only export path and persists/returns the
  flat composite alone — the return type cannot carry the z-stack.
- **Per-layer conditioning**: `AssetInstance` gains `ip_adapter_refs`
  and an ordered `lora_stack`; both ride `PlannedRender` and the
  `ImageGenClient.generate` protocol. Backends that cannot express them
  ignore them (ADR-041 §9); the governed gateway client accepts and
  documents exactly that — the boundary stays closed, no second provider
  path opens.
- **Storage**: columns only — `asset_definitions.rig` (JSONB),
  `asset_instances.ip_adapter_refs` / `lora_stack` / `rig_binding`
  (JSONB, migration 077). Pre-077 rows read back as "no conditioning, no
  rig" without a backfill.
- **HTTP**: rig routes attach to the existing asset-definition router;
  page routes (`/v2/canvas/canvases/{id}/page`, layer regenerate /
  image, composite, export) gate on a wired `LayeredPageService` and
  answer 503 `PAGE_SERVICE_UNAVAILABLE` when the composition has not
  wired one — the honest unavailable state, never a blank.

## Reconciliation with issue text

The issue's widget bullet ("layer widgets contributed via manifest")
depends on #2861's `ExtensionManifest.ui` vocabulary and
`WidgetRegistry`, which do not exist yet. Building them here would
create a parallel contribution authority that #2861 owns, so this ADR
ships the server surface widgets will call (routes above) and defers
the manifest contribution to #2861. The BookMaker shell-rendering DoD
is likewise the pattern-layer work (#2866 and the pattern issues); this
ADR delivers the canonical-store behavior that DoD consumes: a layered
page rendered from canonical stores, one layer regenerated in isolation
with history, export = flat composite.

## Consequences

- Regeneration of a rigged character is guarded before egress; the guard
  is service-level, so every caller path (tool, route, agent) inherits
  it.
- The flat composite is the only durable export artifact; per-layer
  generation intent (conditioning) stays in the store and never leaks
  into an export.
- Non-uniform scale is refused by the flat-page compositor rather than
  silently flattened; if BookMaker needs it, the pixel pipeline gets an
  anisotropic path as a follow-up.
- #2861 lands the manifest vocabulary; until then the page routes are
  the widget-facing surface and the honest-503 is the unmounted-package
  state.
