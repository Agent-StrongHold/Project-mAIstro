# Worksurface design reference (owner HTML)

Status: versioned acceptance reference for #2551 ("Original owner HTML becomes a
versioned acceptance reference"). Parent design delta: #2806.

`index.html` is the owner's interactive prototype of a Project-first
Worksurface: Home Eisenhower matrix across Projects, per-Project worksurface
tabs, three fixed representations (Clips / Preview / Timeline), two adaptive
slots the Workshop Agent fills, per-slot lock, a persistent composer with
consent-gated dictation. It is the starting point for the shell's CSS and the
composition runtime's geometry, not a template to copy page-for-page.

- `preview.png` — rendered reference frame.
- `BACKLOG.md` — latching hands-free Live mode (#2810), deliberately not in
  the prototype.
- Fixture-only content (Rooted Craft Co, Sorrel, Jules) is sample data, not
  canonical state. Acceptance requires real canonical state, visual
  regression and end-to-end actions.

Architecture rule this reference encodes: fixed panels are template data
(a pattern's required representations); the adaptive slots are the package
contribution seam. The shell compiles in only what nearly every user needs;
everything else arrives through the widget registry.
