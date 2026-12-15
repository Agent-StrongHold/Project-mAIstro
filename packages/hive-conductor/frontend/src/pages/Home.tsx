// Workspace Home (#1048, composed through the shared runtime #2554, named
// worksurface views #2806) — Mission-Control composition over canonical
// services.
//
// This page is a projection layer only. The views (Home / Know / Do / Make
// for a new Workspace, then whatever the user makes of them), each view's
// regions and the personal-vs-shared layer come from
// `/v1/workspaces/{id}/home/views` (`services.worksurfaces`, over the same
// `services.home_layouts` store); compact sections come from
// `/…/home/projections`. It owns no Goals, chat, backlog, runs, or adaptive
// authority. `components/WorksurfaceHost` renders the tab strip and the
// selected view through the shared `CompositionRenderer`; responsive
// rearrangement is CSS and ephemeral, and only explicit control writes reach
// the durable, revision-checked layout — the caller's personal layer unless
// they publish.

import { useWorkspaces } from "../context/WorkspaceContext";
import { EmptyState, LoadingSpinner, PageHeader } from "../components/shared";
import { SetupChecklist } from "../components/SetupChecklist";
import { WorksurfaceHost } from "../components/WorksurfaceHost";

export default function Home() {
  const { activeWorkspaceId, ready: workspacesReady } = useWorkspaces();

  return (
    <div style={{ padding: 16 }} data-testid="workspace-home">
      <PageHeader
        title="Home"
        subtitle="Mission Control for this Workspace — compact projections over the same services the API uses."
        helpHref="/docs#workspaces"
      />

      {/* Setup checklist moved here from the retired Dashboard page (#2274):
          renders null while loading or when every step is done/dismissed. */}
      <SetupChecklist />

      {!workspacesReady ? (
        <div data-testid="home-loading" aria-busy="true" aria-label="Loading Workspace Home">
          <LoadingSpinner />
        </div>
      ) : !activeWorkspaceId ? (
        <EmptyState
          title="No Workspace selected"
          action="Open a Workspace tab to load Home"
        />
      ) : (
        <>
          <p style={{ margin: "0 0 12px", fontSize: 13, color: "var(--pencil)" }}>
            Pinning changes presentation only — live domain state still comes
            from the surfaces each region links to.
          </p>
          <WorksurfaceHost
            key={activeWorkspaceId}
            scope={{ host: "home", workspaceId: activeWorkspaceId }}
            testId="home-worksurfaces"
          />
        </>
      )}
    </div>
  );
}
