// Workspace Home (#1048, composed through the shared runtime #2554) —
// Mission-Control composition over canonical services.
//
// This page is a projection layer only: layout, module identity and pin state
// come from `/v1/workspaces/{id}/home/layout` and the composition controls
// (`services.home_layouts` through `routes/composition.py`); compact sections
// come from `/…/home/projections`. It owns no Goals, chat, backlog, runs, or
// adaptive authority. Selecting a compact item navigates to that resource's
// full surface via the projection's own `href` — the same resource id the
// backend returned.
//
// The instance grid is the shared renderer (`components/CompositionRenderer`),
// which hosts every instance — two instances of one module bound to different
// resources each render their own binding and config. Responsive rearrangement
// is CSS and ephemeral; only explicit control writes (add, pin, configure,
// move, resize, remove) reach the durable, revision-checked layout.

import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, apiDelete, apiGet, apiPost } from "../lib/api";
import type { HomeLayout, HomeProjections, HomeRegion } from "../lib/home";
import { layoutPath, pinPath, projectionsPath } from "../lib/home";
import type { CompositionScope, WidgetRepresentation } from "../lib/composition";
import {
  ADDABLE_MODULES,
  addRegionPath,
  regionControlPath,
  removeRegionPath,
} from "../lib/composition";
import { useWorkspaces } from "../context/WorkspaceContext";
import { Card, EmptyState, LoadingSpinner, PageHeader, useToast } from "../components/shared";
import { SetupChecklist } from "../components/SetupChecklist";
import { CompositionRenderer } from "../components/CompositionRenderer";
import { HomeEisenhowerMatrix } from "../components/HomeEisenhowerMatrix";

function homeScope(workspaceId: string): CompositionScope {
  return { host: "home", workspaceId };
}

function applyRegionUpdate(prev: HomeLayout, result: HomeLayout & { ok?: boolean }): HomeLayout {
  void prev;
  return { revision: result.revision, updatedAt: result.updatedAt, regions: result.regions };
}

export default function Home() {
  const { activeWorkspaceId, ready: workspacesReady } = useWorkspaces();
  const toast = useToast();
  const navigate = useNavigate();
  const [layout, setLayout] = useState<HomeLayout | null>(null);
  const [projections, setProjections] = useState<HomeProjections | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const [addModule, setAddModule] = useState<string>("note");

  const load = useCallback(async () => {
    if (!activeWorkspaceId) {
      setLayout(null);
      setProjections(null);
      setError(null);
      setLoading(false);
      return;
    }
    setLoading(true);
    try {
      const [nextLayout, nextProjections] = await Promise.all([
        apiGet<HomeLayout>(layoutPath(activeWorkspaceId)),
        apiGet<HomeProjections>(projectionsPath(activeWorkspaceId)),
      ]);
      setLayout(nextLayout);
      setProjections(nextProjections);
      setError(null);
    } catch (e) {
      const message = e instanceof ApiError ? e.message : "Couldn't load Workspace Home.";
      setError(message);
    } finally {
      setLoading(false);
    }
  }, [activeWorkspaceId]);

  useEffect(() => {
    // Defer the first fetch to a timer tick (same pattern as Goals.tsx): a
    // synchronous load in the effect body cascades a render on mount.
    if (!workspacesReady) return;
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load, workspacesReady]);

  // Display order: dense by position, tie-broken by id — the same order the
  // durable store keeps, re-derived defensively so the renderer's move
  // controls always speak the visible order.
  const regions = useMemo(() => {
    const list = layout?.regions ?? [];
    return [...list].sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
  }, [layout]);

  /** One control write: send it revision-checked, adopt the returned durable
   * layout, and on any refusal say what happened and re-sync. */
  const control = useCallback(
    async (label: string, regionId: string, send: () => Promise<HomeLayout & { ok?: boolean }>) => {
      if (!activeWorkspaceId || layout == null) return;
      setBusyId(regionId);
      try {
        const result = await send();
        setLayout(applyRegionUpdate(layout, result));
      } catch (e) {
        toast(e instanceof ApiError ? e.message : `Couldn't ${label}.`, "error");
        await load();
      } finally {
        setBusyId(null);
      }
    },
    [activeWorkspaceId, layout, toast, load]
  );

  const onTogglePin = (region: HomeRegion) => {
    if (!activeWorkspaceId || layout == null) return;
    setBusyId(region.id);
    apiPost<{ ok: boolean; revision: number; region: HomeRegion | null }>(
      pinPath(activeWorkspaceId, region.id),
      { pinned: !region.pinned, expectedRevision: layout.revision },
    )
      .then((result) => {
        setLayout((prev) => {
          if (!prev) return prev;
          const nextRegions = prev.regions.map((r) =>
            r.id === region.id && result.region
              ? { ...r, ...result.region }
              : r.id === region.id
                ? { ...r, pinned: !region.pinned }
                : r,
          );
          return { ...prev, revision: result.revision, regions: nextRegions };
        });
      })
      .catch(async (e) => {
        toast(e instanceof ApiError ? e.message : "Couldn't update pin.", "error");
        await load();
      })
      .finally(() => setBusyId(null));
  };

  const onConfigure = (region: HomeRegion) => setConfiguringId(region.id);
  const onConfigureCancel = () => setConfiguringId(null);
  const onConfigureSave = (region: HomeRegion, config: Record<string, unknown>) => {
    setConfiguringId(null);
    void control("save the configuration", region.id, () =>
      apiPost<HomeLayout & { ok: boolean }>(
        regionControlPath(homeScope(activeWorkspaceId ?? ""), region.id, "configure"),
        { config, expectedRevision: layout?.revision },
      ),
    );
  };

  const onPersistRepresentation = (
    region: HomeRegion,
    representation: WidgetRepresentation,
  ) => {
    void control("save the widget mode", region.id, () =>
      apiPost<HomeLayout & { ok: boolean }>(
        regionControlPath(homeScope(activeWorkspaceId ?? ""), region.id, "configure"),
        {
          config: region.config ?? {},
          representation,
          expectedRevision: layout?.revision,
        },
      ),
    );
  };

  const onMove = (region: HomeRegion, position: number) => {
    void control("move the widget", region.id, () =>
      apiPost<HomeLayout & { ok: boolean }>(
        regionControlPath(homeScope(activeWorkspaceId ?? ""), region.id, "move"),
        { position, expectedRevision: layout?.revision },
      ),
    );
  };

  const onResize = (region: HomeRegion, size: string) => {
    void control("resize the widget", region.id, () =>
      apiPost<HomeLayout & { ok: boolean }>(
        regionControlPath(homeScope(activeWorkspaceId ?? ""), region.id, "resize"),
        { size, expectedRevision: layout?.revision },
      ),
    );
  };

  const onRemove = (region: HomeRegion) => {
    void control("remove the widget", region.id, () =>
      apiDelete<HomeLayout & { ok: boolean }>(
        `${removeRegionPath(homeScope(activeWorkspaceId ?? ""), region.id)}?expectedRevision=${layout?.revision ?? 0}`,
      ),
    );
  };

  const onAdd = () => {
    if (!activeWorkspaceId || layout == null) return;
    void control("add the widget", "new", () =>
      apiPost<HomeLayout & { ok: boolean }>(addRegionPath(homeScope(activeWorkspaceId)), {
        module: addModule,
        expectedRevision: layout.revision,
      }),
    );
  };

  const onOpen = (href: string) => {
    if (href.startsWith("/")) navigate(href);
    else window.location.assign(href);
  };

  const onRevoked = useCallback(() => {
    setLayout(null);
    setProjections(null);
    setError("Access to this Workspace was revoked.");
  }, []);

  const onLayoutChanged = useCallback((result: HomeLayout & { ok?: boolean }) => {
    setLayout((prev) => applyRegionUpdate(prev ?? { revision: 0, updatedAt: "", regions: [] }, result));
  }, []);

  const scope = activeWorkspaceId ? homeScope(activeWorkspaceId) : null;

  return (
    <div style={{ padding: 16 }} data-testid="workspace-home">
      <PageHeader
        title="Home"
        subtitle="Mission Control for this Workspace — personal Eisenhower priorities and compact projections over the same services the Agent and API use."
        helpHref="/docs#workspaces"
      />

      {/* Setup checklist moved here from the retired Dashboard page (#2274):
          renders null while loading or when every step is done/dismissed. */}
      <SetupChecklist />

      {!workspacesReady || loading ? (
        <div data-testid="home-loading" aria-busy="true" aria-label="Loading Workspace Home">
          <LoadingSpinner />
        </div>
      ) : !activeWorkspaceId || !scope ? (
        <EmptyState
          title="No Workspace selected"
          action="Open a Workspace tab to load Home"
        />
      ) : error ? (
        <Card>
          <p style={{ margin: 0, color: "#c4452a" }} data-testid="home-error">
            {error}
          </p>
          <button type="button" onClick={() => void load()} style={{ marginTop: 8 }}>
            Retry
          </button>
        </Card>
      ) : (
        <>
          <HomeEisenhowerMatrix
            workspaceId={activeWorkspaceId}
            layoutRevision={layout?.revision ?? null}
            onLayoutChanged={onLayoutChanged}
            onRevoked={onRevoked}
            onNavigate={onOpen}
          />
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: 12,
              margin: "0 0 12px",
              flexWrap: "wrap",
            }}
          >
            <p style={{ margin: 0, fontSize: 13, color: "var(--pencil)" }}>
              Pinning changes presentation only — live domain state still comes
              from the surfaces each region links to.
            </p>
            <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
              <label
                htmlFor="home-add-module"
                style={{ fontSize: 12, fontFamily: "var(--mono)", display: "flex", gap: 6, alignItems: "center" }}
              >
                Add widget
                <select
                  id="home-add-module"
                  aria-label="Add widget module"
                  value={addModule}
                  onChange={(e) => setAddModule(e.target.value)}
                  style={{ fontFamily: "var(--mono)", fontSize: 12 }}
                >
                  {ADDABLE_MODULES.map((m) => (
                    <option key={m.module_id} value={m.module_id}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                style={{ fontFamily: "var(--mono)", fontSize: 12 }}
                disabled={busyId !== null}
                data-testid="home-add-widget"
                aria-label="Add widget"
                onClick={onAdd}
              >
                Add
              </button>
            </div>
          </div>
          <CompositionRenderer
            scope={scope}
            regions={regions}
            sections={projections?.sections ?? []}
            busyId={busyId}
            configuringId={configuringId}
            onTogglePin={onTogglePin}
            onConfigure={onConfigure}
            onConfigureSave={onConfigureSave}
            onConfigureCancel={onConfigureCancel}
            onMove={onMove}
            onResize={onResize}
            onRemove={onRemove}
            onOpen={onOpen}
            onPersistRepresentation={onPersistRepresentation}
          />
          {regions.length === 0 && (
            <EmptyState
              title="An empty Home"
              action="Add a widget above, or let the Agent compose this space."
            />
          )}
        </>
      )}
    </div>
  );
}
