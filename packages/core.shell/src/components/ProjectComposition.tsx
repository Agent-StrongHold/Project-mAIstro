// Project composition host (#2554/#2862) — the one composition runtime,
// applied at Project scope inside the canonical Project host (#2553).
//
// ADR-120326-b51e decision 1 makes specialized editing environments
// contextual hosts inside a Project; this component is where they live. It
// owns no domain data and no second authority: the layout, module identity
// and pin state come from `GET /v1/workspaces/{id}/projects/{pid}/composition`
// (`routes/project_widgets.py`), the granular controls speak the same
// revision-checked wire contract `routes/composition.py` serves for Home
// (`services.home_layouts` is the one store behind both hosts), and bound
// instances read their data through the named canonical `widget-data` read.
// The same shared renderer (`components/CompositionRenderer`) hosts every
// instance, so a widget composed on Home and one composed here are the same
// presentation instance shape over the same canonical resource.
//
// The Project host has no standalone projections endpoint (Home's
// `/home/projections` is a Workspace-wide service): unbound instances render
// their honest empty section state, and bound instances always read their
// own binding.

import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, apiDelete, apiGet, apiPost } from "../lib/api";
import type { HomeLayout, HomeRegion } from "../lib/home";
import type { CompositionScope } from "../lib/composition";
import {
  ADDABLE_MODULES,
  addRegionPath,
  compositionPath,
  regionControlPath,
  removeRegionPath,
} from "../lib/composition";
import { Card, useToast } from "./shared";
import { CompositionRenderer } from "./CompositionRenderer";

function projectScope(workspaceId: string, projectId: string): CompositionScope {
  return { host: "project", workspaceId, projectId };
}

function applyRegionUpdate(prev: HomeLayout, result: HomeLayout & { ok?: boolean }): HomeLayout {
  void prev;
  return { revision: result.revision, updatedAt: result.updatedAt, regions: result.regions };
}

export function ProjectComposition({
  workspaceId,
  projectId,
}: {
  workspaceId: string;
  projectId: string;
}) {
  const toast = useToast();
  const navigate = useNavigate();
  const [layout, setLayout] = useState<HomeLayout | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const [addModule, setAddModule] = useState<string>("note");

  const scope = useMemo(() => projectScope(workspaceId, projectId), [workspaceId, projectId]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const next = await apiGet<HomeLayout>(compositionPath(scope));
      setLayout({ revision: next.revision, updatedAt: next.updatedAt, regions: next.regions });
      setError(null);
    } catch (e) {
      const message = e instanceof ApiError ? e.message : "Couldn't load this project's composition.";
      setError(message);
    } finally {
      setLoading(false);
    }
  }, [scope]);

  useEffect(() => {
    // Defer the first fetch to a timer tick (the Home/Goals convention): a
    // synchronous load in the effect body cascades a render on mount.
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load]);

  const regions = useMemo(() => {
    const list = layout?.regions ?? [];
    return [...list].sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
  }, [layout]);

  /** One control write: send it revision-checked, adopt the returned durable
   * layout, and on any refusal say what happened and re-sync. */
  const control = useCallback(
    async (label: string, regionId: string, send: () => Promise<HomeLayout & { ok?: boolean }>) => {
      if (layout == null) return;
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
    [layout, toast, load]
  );

  const onTogglePin = (region: HomeRegion) => {
    if (layout == null) return;
    setBusyId(region.id);
    apiPost<{ ok: boolean; revision: number; region: HomeRegion | null }>(
      regionControlPath(scope, region.id, "pin"),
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

  const onAdd = () => {
    if (layout == null) return;
    void control("add the widget", "new", () =>
      apiPost<HomeLayout & { ok: boolean }>(addRegionPath(scope), {
        module: addModule,
        expectedRevision: layout.revision,
      }),
    );
  };

  const onOpen = (href: string) => {
    if (href.startsWith("/")) navigate(href);
    else window.location.assign(href);
  };

  return (
    <section
      aria-label="Project composition"
      className="project-composition"
      data-testid="project-composition"
      style={{ padding: 16 }}
    >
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
          Widgets are this project's contextual surfaces — references into the
          same canonical services the Agent and API use. Pinning changes
          presentation only.
        </p>
        <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <label
            htmlFor="project-add-module"
            style={{ fontSize: 12, fontFamily: "var(--mono)", display: "flex", gap: 6, alignItems: "center" }}
          >
            Add widget
            <select
              id="project-add-module"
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
            data-testid="project-add-widget"
            aria-label="Add widget"
            onClick={onAdd}
          >
            Add
          </button>
        </div>
      </div>
      {loading ? (
        <p className="muted" data-testid="project-composition-loading" aria-busy="true">
          Loading this project&#39;s composition&#8230;
        </p>
      ) : error ? (
        <Card>
          <p style={{ margin: 0, color: "#c4452a" }} data-testid="project-composition-error">
            {error}
          </p>
          <button type="button" onClick={() => void load()} style={{ marginTop: 8 }}>
            Retry
          </button>
        </Card>
      ) : (
        <>
          <CompositionRenderer
            scope={scope}
            regions={regions}
            sections={[]}
            busyId={busyId}
            configuringId={configuringId}
            onTogglePin={onTogglePin}
            onConfigure={(region) => setConfiguringId(region.id)}
            onConfigureSave={(region, config) => {
              setConfiguringId(null);
              void control("save the configuration", region.id, () =>
                apiPost<HomeLayout & { ok: boolean }>(
                  regionControlPath(scope, region.id, "configure"),
                  { config, expectedRevision: layout?.revision },
                ),
              );
            }}
            onConfigureCancel={() => setConfiguringId(null)}
            onMove={(region, position) => {
              void control("move the widget", region.id, () =>
                apiPost<HomeLayout & { ok: boolean }>(
                  regionControlPath(scope, region.id, "move"),
                  { position, expectedRevision: layout?.revision },
                ),
              );
            }}
            onResize={(region, size) => {
              void control("resize the widget", region.id, () =>
                apiPost<HomeLayout & { ok: boolean }>(
                  regionControlPath(scope, region.id, "resize"),
                  { size, expectedRevision: layout?.revision },
                ),
              );
            }}
            onRemove={(region) => {
              void control("remove the widget", region.id, () =>
                apiDelete<HomeLayout & { ok: boolean }>(
                  `${removeRegionPath(scope, region.id)}?expectedRevision=${layout?.revision ?? 0}`,
                ),
              );
            }}
            onOpen={onOpen}
          />
          {regions.length === 0 && (
            <p className="muted" data-testid="project-composition-empty">
              No widgets in this project yet — add one above, or let the Agent compose this space.
            </p>
          )}
        </>
      )}
    </section>
  );
}
