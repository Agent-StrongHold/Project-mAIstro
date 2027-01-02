# maistro-workshop

mAIstro's Workshop UI. New build under epic [#3220](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3220) / slice [#3225](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3225). Hive Conductor is a capability checklist only — no Hive frontend reuse.

## Layout

- `frontend/` — Vite + React + TypeScript SPA
- `frontend/src/primitives/` — shared embeddable UI primitives (typed I/O bound to project data)
- `frontend/src/widgets/` — reusable widgets (lyrics planner, compositor, and so on). These are tools you put on a canvas, not pages.
- `frontend/src/templates/` — template data: which widgets a project starts with, and each widget’s size and position.
- `frontend/src/host/WorkshopHost.tsx` — the one Workshop screen. It reads a template and draws those widgets on the canvas.
- `src/maistro_workshop/` — Python package stub (uv workspace member)

Do not add a separate React page for each template. A new template is more of that data: which widgets, what size, where.

The canvas compositor is for image and video work (video is moving images). Other templates name a different main widget.

Starter tabs are Know, Do, Write, Make, and Build. Those pages are shortcuts into the template library, so the screen is not empty when someone starts. Home opens those starter pages. Build opens the full template library. Opening a zoomlink draws that template on the same screen. A starter tab can be renamed or deleted. Fresh pages include tutorial content. The user can edit it, delete a row, or dismiss the tutorial note.

That screen applies the settled A/B rules to the template data: Move unlocks drag and corner resize; Pin owns position and size; adding a widget can rearrange unpinned ones; Find and Create run in the bottom bar; an empty page stays blank while the bar asks what to put there; fill interviews stay in the bar; Edit changes the primitives on that widget, Done leaves Edit, and the widget body follows the current primitives; zoom fills the canvas; context links stay hidden until Edit Context Links; a saved widget combo is a viewport page opened from a zoomlink. Open `?template=blank` for an empty page.

## Dev

```bash
cd packages/maistro-workshop/frontend
npm ci
npm run dev      # http://127.0.0.1:5180
npm test
npm run build
```

Generator backends that are not wired yet surface an honest **can't run this yet** state in the Agent bar — never on the tool face, never as fake output.
