# Workshop Library and creative workflows: porting checklist

> **Owner direction (2026-12-28):** [Core, server and Workshop](../architecture/CORE-SERVER-WORKSHOP.md) takes precedence over this document. Domain behavior goes in `maistro-core`, the API and UI-enabling functionality in `maistro-server`, and the UI is built new in `packages/maistro-workshop`. Hive Conductor is the checklist of capabilities to reimplement. The destination is the new stack.

This branch is a starting slice, not an end-to-end product release. Port its three features independently and exercise them on the destination branch's real Workshop host.

## Implemented boundaries

- `maistro.workshop.library_file`: offline YAML widget/layout definitions and deterministic JSONL file round-trip. A layout contains ordinary tabs and placements of governed-module presets. Not a durable Workspace restore or renderer registration.
- Fixed-page Canvas editor: named parent sockets, nested translations, editable scene JSON download/reopen. Not remote scene persistence, rotation/scale inheritance, a timeline, or a video provider.
- Workspace Agent dock: one user-required text passage for the next conversational model request. It travels outside the history slice and through the ordinary untrusted-input gate. Not a project asset resolver or multimodal context selector.

## Next acceptance journeys

1. Start with a blank Workspace. Apply Make as a **template**, distribute widgets across Build and Review, and restore the actual arrangement in a fresh Workspace. No `/workshop/make` dependency. Extend author/preview/export/import to agents and graphs. Restore definitions, never credentials or grants; importing does not execute.
2. Connect the stable Workspace Agent to bounded real Builder runs and expose Fleet on ordinary tabs. Archie architects, Reva reviews, Audrey audits the reviews, Val evaluates. Preserve provenance across handoffs.
3. Connect editable creative artifacts to canonical design revisions. Use `maistro-design` for the brief and revisions, Canvas plus specialist tools for visuals, and a document editor for prose. Prove DOCX/HTML/PDF writing and whole-deck HTML/PPTX/PDF exports from saved revisions. Support layered images, flyers, posters and physical-size cards. Backing up a layout is not publishing the artwork.
4. Save a character seated in a car with a ball attached to the hand. Reopen from Workspace storage and detach without a jump. Keep edit locks, scene continuity, attachment and occlusion distinct.
5. Build a two-shot sequence: audience, purpose, working title and desired response → script and setting → two viewpoints of one locked scene → shot list/storyboard → song (style, lyrics, tempo, voice) and timed animatic → image-to-video takes → reviewed cut. A retake must not overwrite the scene, song or other shot. Store real image crops and video ranges with notes and immutable references.
6. The agent chooses relevant material; the user can **require** context per request, shot/retakes, or project. Show selected vs pinned, reserve capacity before optional items, check destination access and receiving-model capabilities, and record what was actually delivered. If the requested form cannot be sent, block before generation and offer explicit alternatives. Do not silently replace a clip with a still.
