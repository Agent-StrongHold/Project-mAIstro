# maistro-workshop

mAIstro's Workshop UI. New build under epic [#3220](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3220) / slice [#3225](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3225). Hive Conductor is a capability checklist only — no Hive frontend reuse.

## Layout

- `frontend/` — Vite + React + TypeScript SPA
- `frontend/src/primitives/` — shared embeddable UI primitives (typed I/O bound to project data)
- `frontend/src/widgets/` — reusable widget catalog + faces (not pages)
- `frontend/src/templates/` — template **data** (`WorkspaceTemplate` layout defaults: which widgets, size, where)
- `frontend/src/host/` — one `WorkshopHost` that materializes a template and renders it
- `src/maistro_workshop/` — Python package stub (uv workspace member)

Do not add a bespoke `*Page.tsx` per template. A new template is a data record that names catalog widgets and layout defaults.

## Dev

```bash
cd packages/maistro-workshop/frontend
npm ci
npm run dev      # http://127.0.0.1:5180
npm test
npm run build
```

Generator backends that are not wired yet surface an honest **can't run this yet** state in the Agent bar — never on the tool face, never as fake output.
