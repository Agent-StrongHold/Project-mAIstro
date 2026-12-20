// Workspace Home (#1048, composed through the shared runtime #2554) —
// Calm Chrome-New-Tab style landing surface over canonical services.
//
// Zero hardcoded PM-Fleet connectors or setup checklists: connectors live in
// the opt-in Addons & Connectors Library. Empty adaptive placeholder regions
// stay hidden unless pinned, populated, or explicitly expanded by the user.

import { type FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowRight, Blocks, Play, Plus, Sparkles } from "lucide-react";
import { ApiError, apiDelete, apiGet, apiPost } from "../lib/api";
import { dispatchAgentPrompt, openAddonLibrary } from "../lib/addonLibrary";
import type { HomeLayout, HomeProjectionSection, HomeProjections, HomeRegion } from "../lib/home";
import { adaptiveDismissPath, layoutPath, pinPath, projectionsPath } from "../lib/home";
import type { CompositionScope, WidgetRepresentation } from "../lib/composition";
import {
  ADDABLE_MODULES,
  addRegionPath,
  moduleForRegion,
  regionControlPath,
  removeRegionPath,
} from "../lib/composition";
import { useWorkspaces } from "../context/WorkspaceContext";
import { Card, EmptyState, LoadingSpinner, useToast } from "../components/shared";
import { CompositionRenderer } from "../components/CompositionRenderer";
import { HomeEisenhowerMatrix } from "../components/HomeEisenhowerMatrix";

function homeScope(workspaceId: string): CompositionScope {
  return { host: "home", workspaceId };
}

function applyRegionUpdate(prev: HomeLayout, result: HomeLayout & { ok?: boolean }): HomeLayout {
  void prev;
  return { revision: result.revision, updatedAt: result.updatedAt, regions: result.regions };
}

function regionHasVisibleContent(
  region: HomeRegion,
  sections: HomeProjectionSection[],
  configuringId: string | null,
): boolean {
  if (region.pinned) return true;
  if (configuringId === region.id) return true;
  if (region.resource_type !== "none" && region.resource_id != null) return true;
  if (moduleForRegion(region) === "note") {
    return typeof region.config?.text === "string" && region.config.text.trim().length > 0;
  }
  const section = sections.find((s) => s.kind === region.kind);
  return Boolean(section && section.status === "ok" && section.items.length > 0);
}

export default function Home() {
  const { activeWorkspace, activeWorkspaceId, ready: workspacesReady } = useWorkspaces();
  const toast = useToast();
  const navigate = useNavigate();
  const [layout, setLayout] = useState<HomeLayout | null>(null);
  const [projections, setProjections] = useState<HomeProjections | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const [prompt, setPrompt] = useState("");
  const [addMenuOpen, setAddMenuOpen] = useState(false);
  const [showEmptyAdaptive, setShowEmptyAdaptive] = useState(true);
  const addMenuRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!addMenuOpen) return;
    const onDocClick = (event: MouseEvent) => {
      if (addMenuRef.current && !addMenuRef.current.contains(event.target as Node)) {
        setAddMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setAddMenuOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [addMenuOpen]);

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
    if (!workspacesReady) return;
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load, workspacesReady]);

  const allRegions = useMemo(() => {
    const list = layout?.regions ?? [];
    return [...list].sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
  }, [layout]);

  const sections = useMemo(() => projections?.sections ?? [], [projections]);

  const emptyAdaptiveCount = useMemo(
    () => allRegions.filter((region) => !regionHasVisibleContent(region, sections, configuringId)).length,
    [allRegions, sections, configuringId],
  );

  const visibleRegions = useMemo(() => {
    if (showEmptyAdaptive) return allRegions;
    return allRegions.filter((region) => regionHasVisibleContent(region, sections, configuringId));
  }, [allRegions, sections, configuringId, showEmptyAdaptive]);

  const hiddenEmptyCount = allRegions.length - visibleRegions.length;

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
    [activeWorkspaceId, layout, toast, load],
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

  const onMove = (region: HomeRegion, visibleTargetPosition: number) => {
    const targetRegion = visibleRegions[visibleTargetPosition];
    const fullPosition = targetRegion
      ? allRegions.findIndex((candidate) => candidate.id === targetRegion.id)
      : visibleTargetPosition;
    const position = fullPosition >= 0 ? fullPosition : visibleTargetPosition;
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

  const onDismiss = (region: HomeRegion) => {
    if (!activeWorkspaceId || layout == null || region.pinned) return;
    void control("dismiss the adaptive widget", region.id, async () => {
      try {
        await apiPost(adaptiveDismissPath(activeWorkspaceId), {
          itemType: region.resource_type !== "none" ? region.resource_type : region.kind,
          itemId: region.resource_id ?? region.id,
        });
      } catch {
        // Best-effort preference recording; still remove the unpinned slot below.
      }
      return apiDelete<HomeLayout & { ok: boolean }>(
        `${removeRegionPath(homeScope(activeWorkspaceId), region.id)}?expectedRevision=${layout.revision}`,
      );
    });
  };

  const onAddModule = (moduleId: string) => {
    if (!activeWorkspaceId || layout == null) return;
    setAddMenuOpen(false);
    void control("add the widget", "new", async () => {
      const result = await apiPost<HomeLayout & { ok: boolean }>(
        addRegionPath(homeScope(activeWorkspaceId)),
        {
          module: moduleId,
          expectedRevision: layout.revision,
        },
      );
      if (moduleId === "note") {
        const added = result.regions.find(
          (r) => !layout.regions.some((prev) => prev.id === r.id),
        );
        if (added) setConfiguringId(added.id);
      } else {
        setShowEmptyAdaptive(true);
      }
      return result;
    });
  };

  const onOpen = (href: string) => {
    if (href.startsWith("/")) navigate(href);
    else window.location.assign(href);
  };

  function handleCommandSubmit(event: FormEvent) {
    event.preventDefault();
    const trimmed = prompt.trim();
    dispatchAgentPrompt(trimmed);
    setPrompt("");
  }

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
    <div className="home-canvas" data-testid="workspace-home">
      <section className="home-hero" aria-label="Workspace Home">
        <div className="home-hero-heading">
          <h1 className="home-eyebrow">Home</h1>
          <p className="home-greeting">
            {activeWorkspace ? activeWorkspace.name : "mAIstro's Workshop"}
          </p>
          <p className="home-subtitle">
            Start with a question, open a Project tab above, or add surfaces as you need them.
          </p>
        </div>

        <form className="home-command-bar" onSubmit={handleCommandSubmit} role="search" aria-label="Ask Workshop Agent">
          <Sparkles size={18} strokeWidth={1.7} className="home-command-icon" aria-hidden="true" />
          <input
            type="text"
            className="home-command-input"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="Ask your Workshop Agent anything — plan a goal, inspect a run, or start a surface…"
            aria-label="Ask your Workshop Agent"
            data-testid="home-agent-command-input"
          />
          <button
            type="submit"
            className="home-command-submit"
            data-testid="home-agent-command-submit"
          >
            <span>Ask</span>
            <ArrowRight size={15} strokeWidth={2} aria-hidden="true" />
          </button>
        </form>

        <div className="home-quick-chips">
          <button
            type="button"
            className="home-chip"
            onClick={() => openAddonLibrary()}
          >
            <Blocks size={14} strokeWidth={1.7} aria-hidden="true" />
            <span>Browse Addon Library</span>
          </button>
          <button
            type="button"
            className="home-chip"
            onClick={() => navigate("/dag-runs")}
          >
            <Play size={14} strokeWidth={1.7} aria-hidden="true" />
            <span>View Runs</span>
          </button>
          <div className="home-add-widget-wrap" ref={addMenuRef}>
            <button
              type="button"
              className="home-chip"
              aria-haspopup="menu"
              aria-expanded={addMenuOpen}
              disabled={busyId !== null || !activeWorkspaceId || layout == null}
              data-testid="home-add-widget"
              onClick={() => setAddMenuOpen((open) => !open)}
            >
              <Plus size={14} strokeWidth={1.9} aria-hidden="true" />
              <span>Add surface widget</span>
            </button>
            {addMenuOpen && (
              <div className="home-add-widget-menu" role="menu" aria-label="Add surface widget">
                {ADDABLE_MODULES.map((m) => (
                  <button
                    key={m.module_id}
                    type="button"
                    role="menuitem"
                    className="chrome-menu-item"
                    onClick={() => onAddModule(m.module_id)}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            )}
          </div>
          {hiddenEmptyCount > 0 && (
            <button
              type="button"
              className="home-chip home-chip-subtle"
              onClick={() => setShowEmptyAdaptive(true)}
            >
              Show {hiddenEmptyCount} empty adaptive {hiddenEmptyCount === 1 ? "slot" : "slots"}
            </button>
          )}
          {showEmptyAdaptive && emptyAdaptiveCount > 0 && (
            <button
              type="button"
              className="home-chip home-chip-subtle"
              onClick={() => setShowEmptyAdaptive(false)}
            >
              Hide empty slots
            </button>
          )}
        </div>
      </section>

      {!workspacesReady || loading ? (
        <div data-testid="home-loading" aria-busy="true" aria-label="Loading Workspace Home">
          <LoadingSpinner />
        </div>
      ) : !activeWorkspaceId || !scope ? (
        <EmptyState
          title="No Workspace selected"
          action="Choose or create a Workspace from the top bar"
        />
      ) : error ? (
        <Card>
          <p style={{ margin: 0, color: "var(--danger)" }} data-testid="home-error">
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
          {visibleRegions.length > 0 && (
            <section className="home-surfaces-section" aria-label="Active Home surfaces">
              <div className="home-surfaces-header">
                <h2 className="home-surfaces-title">Active surfaces</h2>
                <span className="home-surfaces-hint">
                  Showing pinned and active projections
                </span>
              </div>
              <CompositionRenderer
                scope={scope}
                regions={visibleRegions}
                sections={sections}
                busyId={busyId}
                configuringId={configuringId}
                onTogglePin={onTogglePin}
                onConfigure={onConfigure}
                onConfigureSave={onConfigureSave}
                onConfigureCancel={onConfigureCancel}
                onMove={onMove}
                onResize={onResize}
                onRemove={onRemove}
                onDismiss={onDismiss}
                onOpen={onOpen}
                onPersistRepresentation={onPersistRepresentation}
              />
            </section>
          )}
        </>
      )}
    </div>
  );
}
