# #2553 repair: workspace-tabs skeleton harness mounts a Router

`hive-conductor-e2e-ui` failed deterministically at `tests/e2e/workspace-tabs-skeleton.spec.ts`:
`WorkspaceTabs` (#2553) now calls `useNavigate()`/`useLocation()` at the top of the
component — the shipped app mounts it under `main.tsx`'s `BrowserRouter` — but this
spec's esbuild harness rendered `<WorkspaceTabs />` inside `ElevationProvider >
WorkspaceProvider` with no Router, so react-router threw during render and the
skeleton under test never appeared.

The repair is harness-only: the generated entry wraps the subtree in
`MemoryRouter` (the same composition reason as the existing `ElevationProvider`
comment). No shipped `frontend/src` file changed, no test was added or removed,
and the collected node IDs of `packages/hive-conductor/tests/e2e` are unchanged —
so no `inventory-delta` block is recorded here.

The same repair round regenerated
`packages/hive-conductor/frontend/src/api/types.gen.ts` from the backend OpenAPI
document (`dump-hive-openapi.py` + `gen:api`, +394 lines: the
`/v1/workspaces/{workspace_id}/projects` routes). Generated files carry no test
identities; `scripts/check-frontend-typed-client.py` reports none new.
