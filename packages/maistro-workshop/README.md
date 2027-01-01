# maistro-workshop

mAIstro's Workshop UI. New build under epic [#3220](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3220) / slice [#3225](https://github.com/Agent-StrongHold/Project-mAIstro/issues/3225). Hive Conductor is a capability checklist only — no Hive frontend reuse.

## Layout

- `frontend/` — Vite + React + TypeScript SPA
- `frontend/src/primitives/` — shared embeddable UI primitives (typed I/O bound to project data)
- `frontend/src/templates/music-video/` — first template page (**compositor-first**: Canvas compositor is the main stage; other tools publish assets onto a shared shelf the compositor reads)
- `src/maistro_workshop/` — Python package stub (uv workspace member)

## Dev

```bash
cd packages/maistro-workshop/frontend
npm ci
npm run dev      # http://127.0.0.1:5180
npm test
npm run build
```

Generator backends that are not wired yet surface an honest **can't run this yet** state in the Agent bar — never on the tool face, never as fake output.
