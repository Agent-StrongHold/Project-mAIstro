// Workspace Home (#1048, composed through the shared runtime #2554 +
// 4-layer themable/templateable Workshop UX: Look / Frame / View / Assist).
//
// Q1 (`home_only_seeded`): Home, Know, Do, Make are seeded, editable,
// reorderable, user-deletable starter spaces inside Home ONLY. Projects NEVER
// receive forced starter bundles.
//
// Each Home space independently picks its declarative View template (`Front Page`,
// `Today List`, `Stage Board`, `Timeline River`, `Decision Stack`, `Knowledge Grid`,
// `Focused Editor`), and the user can zoom out to Overview (`Canvas | Tabs`)
// and click any space to lock right back into an ordinary page.

import { useCallback, useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowLeft, ArrowRight, Pencil, Plus, Trash2 } from "lucide-react";
import { ApiError, apiDelete, apiPost } from "../lib/api";
import type { HomeLayout, HomeRegion } from "../lib/home";
import { pinPath } from "../lib/home";
import type { CompositionScope } from "../lib/composition";
import {
  ADDABLE_MODULES,
  addRegionPath,
  regionControlPath,
  removeRegionPath,
} from "../lib/composition";
import {
  deleteHomeSpace,
  renameHomeSpace,
  reorderHomeSpace,
  resetHomeSpaces,
  setActiveHomeSpaceId,
  setHomeSpaceView,
  setOverviewMode,
} from "../lib/homeSpaces";
import type { ViewTemplateId } from "../lib/viewTemplates";
import {
  getSelectableTemplatesForSpaceKind,
  getViewTemplate,
} from "../lib/viewTemplates";
import { assistText, requiresStepConfirmation } from "../lib/assist";
import { useWorkspaces } from "../context/WorkspaceContext";
import { useAssist, useHomeSpaces } from "../hooks/useWorkshopLayers";
import { useWorkshopData } from "../hooks/useWorkshopData";
import { Card, EmptyState, LoadingSpinner, useToast } from "../components/shared";
import { SetupChecklist } from "../components/SetupChecklist";
import { CompositionRenderer } from "../components/CompositionRenderer";
import { TemplateLibraryModal } from "../components/TemplateLibraryModal";
import { FrontPageView } from "../components/views/FrontPageView";
import { TodayListView } from "../components/views/TodayListView";
import { StageBoardView } from "../components/views/StageBoardView";
import { TimelineRiverView } from "../components/views/TimelineRiverView";
import { DecisionStackView } from "../components/views/DecisionStackView";
import { KnowledgeGridView } from "../components/views/KnowledgeGridView";
import { FocusedEditorView } from "../components/views/FocusedEditorView";
import { SpacesOverviewMap } from "../components/views/SpacesOverviewMap";
import { InlineConfirmBar } from "../components/views/PresentationPrimitives";

function homeScope(workspaceId: string): CompositionScope {
  return { host: "home", workspaceId };
}

export default function Home() {
  const { activeWorkspaceId, ready: workspacesReady } = useWorkspaces();
  const toast = useToast();
  const navigate = useNavigate();
  const assist = useAssist();
  const spacesState = useHomeSpaces();
  const data = useWorkshopData(workspacesReady ? activeWorkspaceId : null);

  const [busyId, setBusyId] = useState<string | null>(null);
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const [addModule, setAddModule] = useState<string>("note");
  const [showWidgets, setShowWidgets] = useState(false);
  const [showSetupChecklist, setShowSetupChecklist] = useState(false);
  const [libraryOpen, setLibraryOpen] = useState(false);
  const [renamingSpaceId, setRenamingSpaceId] = useState<string | null>(null);
  const [renameDraft, setRenameDraft] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  const activeSpace =
    spacesState.spaces.find((s) => s.id === spacesState.activeSpaceId) ??
    spacesState.spaces[0] ??
    null;
  const activeSpaceIdx = activeSpace
    ? spacesState.spaces.findIndex((s) => s.id === activeSpace.id)
    : -1;

  const regions = useMemo(() => {
    const list = data.layout?.regions ?? [];
    return [...list].sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
  }, [data.layout]);

  const control = useCallback(
    async (
      label: string,
      regionId: string,
      send: () => Promise<HomeLayout & { ok?: boolean }>,
    ) => {
      if (!activeWorkspaceId || data.layout == null) return;
      setBusyId(regionId);
      try {
        await send();
        await data.refresh();
      } catch (e) {
        toast(e instanceof ApiError ? e.message : `Couldn't ${label}.`, "error");
        await data.refresh();
      } finally {
        setBusyId(null);
      }
    },
    [activeWorkspaceId, data, toast],
  );

  const onTogglePin = (region: HomeRegion) => {
    if (!activeWorkspaceId || data.layout == null) return;
    setBusyId(region.id);
    apiPost<{ ok: boolean; revision: number; region: HomeRegion | null }>(
      pinPath(activeWorkspaceId, region.id),
      { pinned: !region.pinned, expectedRevision: data.layout.revision },
    )
      .then(() => data.refresh())
      .catch(async (e) => {
        toast(e instanceof ApiError ? e.message : "Couldn't update pin.", "error");
        await data.refresh();
      })
      .finally(() => setBusyId(null));
  };

  const onConfigureSave = (region: HomeRegion, config: Record<string, unknown>) => {
    setConfiguringId(null);
    void control("save the configuration", region.id, () =>
      apiPost<HomeLayout & { ok: boolean }>(
        regionControlPath(homeScope(activeWorkspaceId ?? ""), region.id, "configure"),
        { config, expectedRevision: data.layout?.revision },
      ),
    );
  };

  const onMove = (region: HomeRegion, position: number) => {
    void control("move the widget", region.id, () =>
      apiPost<HomeLayout & { ok: boolean }>(
        regionControlPath(homeScope(activeWorkspaceId ?? ""), region.id, "move"),
        { position, expectedRevision: data.layout?.revision },
      ),
    );
  };

  const onResize = (region: HomeRegion, size: string) => {
    void control("resize the widget", region.id, () =>
      apiPost<HomeLayout & { ok: boolean }>(
        regionControlPath(homeScope(activeWorkspaceId ?? ""), region.id, "resize"),
        { size, expectedRevision: data.layout?.revision },
      ),
    );
  };

  const onRemove = (region: HomeRegion) => {
    void control("remove the widget", region.id, () =>
      apiDelete<HomeLayout & { ok: boolean }>(
        `${removeRegionPath(homeScope(activeWorkspaceId ?? ""), region.id)}?expectedRevision=${data.layout?.revision ?? 0}`,
      ),
    );
  };

  const onAdd = () => {
    const currentLayout = data.layout;
    if (!activeWorkspaceId || currentLayout == null) return;
    void control("add the widget", "new", () =>
      apiPost<HomeLayout & { ok: boolean }>(addRegionPath(homeScope(activeWorkspaceId)), {
        module: addModule,
        expectedRevision: currentLayout.revision,
      }),
    );
  };

  const onOpen = (href: string) => {
    if (href.startsWith("/")) navigate(href);
    else window.location.assign(href);
  };

  function handleRenameSubmit(e: FormEvent) {
    e.preventDefault();
    if (renamingSpaceId && renameDraft.trim()) {
      renameHomeSpace(renamingSpaceId, renameDraft.trim());
    }
    setRenamingSpaceId(null);
    setRenameDraft("");
  }

  function requestDeleteSpace(spaceId: string) {
    if (requiresStepConfirmation(assist)) {
      setConfirmDeleteId(spaceId);
      return;
    }
    deleteHomeSpace(spaceId);
    toast("Removed space from Home", "ok");
  }

  const scope = activeWorkspaceId ? homeScope(activeWorkspaceId) : null;
  const activeTemplate = activeSpace ? getViewTemplate(activeSpace.viewTemplateId) : null;
  const selectableTemplates = activeSpace
    ? getSelectableTemplatesForSpaceKind(activeSpace.kind)
    : [];

  return (
    <div className="ws-page" data-testid="workspace-home">
      {!workspacesReady || data.loading ? (
        <div data-testid="home-loading" aria-busy="true" aria-label="Loading Workspace Home">
          <LoadingSpinner />
        </div>
      ) : !activeWorkspaceId || !scope ? (
        <EmptyState
          title="No Workspace selected"
          action="Open the Workspace menu above to select or create a Workspace"
        />
      ) : data.error ? (
        <Card>
          <p style={{ margin: 0, color: "var(--danger)" }} data-testid="home-error">
            {data.error}
          </p>
          <button type="button" className="ws-btn" onClick={() => void data.refresh()} style={{ marginTop: 8 }}>
            Retry
          </button>
        </Card>
      ) : spacesState.spaces.length === 0 ? (
        <div className="ws-card" data-testid="home-no-spaces">
          <h1 style={{ margin: 0, fontSize: 24 }}>Your Home has no spaces yet</h1>
          <p style={{ margin: 0, color: "var(--muted)" }}>
            Starter spaces are optional and user-deletable. Add a custom space, open the Template Pack Library, or restore the starter spaces (Home, Know, Do, Make).
          </p>
          <div className="ws-actions-row">
            <button
              type="button"
              className="ws-btn ws-btn-primary"
              onClick={() => setLibraryOpen(true)}
            >
              + Add Space or Pack
            </button>
            <button
              type="button"
              className="ws-btn"
              onClick={() => resetHomeSpaces()}
            >
              Restore Home / Know / Do / Make
            </button>
          </div>
        </div>
      ) : (
        <>
          {/* Space Header: editable/reorderable/deletable space + View template switcher + Tabs|Canvas */}
          <header className="ws-space-header">
            <div className="ws-space-title-group">
              {activeSpace && renamingSpaceId === activeSpace.id ? (
                <form onSubmit={handleRenameSubmit} className="ws-space-title-row">
                  <input
                    id="ws-rename-space"
                    aria-label="Rename space"
                    className="ws-input"
                    value={renameDraft}
                    onChange={(e) => setRenameDraft(e.target.value)}
                  />
                  <button type="submit" className="ws-btn ws-btn-primary">
                    Save
                  </button>
                  <button
                    type="button"
                    className="ws-btn"
                    onClick={() => setRenamingSpaceId(null)}
                  >
                    Cancel
                  </button>
                </form>
              ) : (
                <div className="ws-space-title-row">
                  <h1 className="ws-space-title">
                    {spacesState.overviewMode === "canvas"
                      ? assistText("Spaces Overview", "All Home Spaces", assist)
                      : activeSpace?.name ?? "Home"}
                  </h1>
                  {spacesState.overviewMode === "tabs" && activeSpace && (
                    <div className="ws-meta-row">
                      <button
                        type="button"
                        className="ws-btn ws-btn-ghost"
                        aria-label={`Rename ${activeSpace.name}`}
                        title="Rename space"
                        onClick={() => {
                          setRenamingSpaceId(activeSpace.id);
                          setRenameDraft(activeSpace.name);
                        }}
                      >
                        <Pencil size={15} aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className="ws-btn ws-btn-ghost"
                        aria-label={`Move ${activeSpace.name} left`}
                        title="Move tab left"
                        disabled={activeSpaceIdx <= 0}
                        onClick={() => reorderHomeSpace(activeSpace.id, "left")}
                      >
                        <ArrowLeft size={15} aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className="ws-btn ws-btn-ghost"
                        aria-label={`Move ${activeSpace.name} right`}
                        title="Move tab right"
                        disabled={activeSpaceIdx === -1 || activeSpaceIdx >= spacesState.spaces.length - 1}
                        onClick={() => reorderHomeSpace(activeSpace.id, "right")}
                      >
                        <ArrowRight size={15} aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className="ws-btn ws-btn-ghost"
                        aria-label={`Delete ${activeSpace.name} space`}
                        title="Delete space from Home"
                        onClick={() => requestDeleteSpace(activeSpace.id)}
                      >
                        <Trash2 size={15} aria-hidden="true" />
                      </button>
                    </div>
                  )}
                </div>
              )}
              <p className="ws-space-subtitle">
                {spacesState.overviewMode === "canvas"
                  ? "Zoomed-out map of your Home spaces — pick any space to return to an ordinary page."
                  : activeTemplate?.shortDescription ??
                    "Canonical projection over your active Workspace services."}
              </p>
            </div>

            <div className="ws-space-controls">
              {spacesState.overviewMode === "tabs" && activeSpace && (
                <label
                  htmlFor="ws-space-view-switcher"
                  style={{ display: "inline-flex", alignItems: "center", gap: 6, fontSize: 13, fontWeight: 600 }}
                >
                  <span style={{ color: "var(--muted)" }}>View</span>
                  <select
                    id="ws-space-view-switcher"
                    className="ws-select"
                    data-testid="space-view-switcher"
                    value={activeSpace.viewTemplateId}
                    onChange={(e) =>
                      setHomeSpaceView(activeSpace.id, e.target.value as ViewTemplateId)
                    }
                  >
                    {selectableTemplates.map((tpl) => (
                      <option key={tpl.id} value={tpl.id}>
                        {assistText(tpl.name, tpl.plainName, assist)}
                      </option>
                    ))}
                  </select>
                </label>
              )}

              <div className="ws-segmented" role="group" aria-label="Overview mode">
                <button
                  type="button"
                  aria-pressed={spacesState.overviewMode === "tabs"}
                  data-testid="overview-mode-tabs"
                  onClick={() => setOverviewMode("tabs")}
                >
                  Tabs
                </button>
                <button
                  type="button"
                  aria-pressed={spacesState.overviewMode === "canvas"}
                  data-testid="overview-mode-canvas"
                  onClick={() => setOverviewMode("canvas")}
                >
                  Canvas
                </button>
              </div>

              <button
                type="button"
                className="ws-btn"
                data-testid="open-library-btn"
                onClick={() => setLibraryOpen(true)}
              >
                <Plus size={15} aria-hidden="true" />
                <span>Add / Packs</span>
              </button>
            </div>
          </header>

          {confirmDeleteId && (
            <InlineConfirmBar
              prompt={`Remove the "${spacesState.spaces.find((s) => s.id === confirmDeleteId)?.name ?? "selected"}" space from Home? You can always add it back later.`}
              confirmLabel="Remove space"
              onConfirm={() => {
                deleteHomeSpace(confirmDeleteId);
                setConfirmDeleteId(null);
                toast("Removed space from Home", "ok");
              }}
              onCancel={() => setConfirmDeleteId(null)}
            />
          )}

          {/* Active Space Content OR Zoomable Overview Map */}
          {spacesState.overviewMode === "canvas" ? (
            <SpacesOverviewMap
              spaces={spacesState.spaces}
              activeSpaceId={activeSpace?.id ?? null}
              data={data}
              assist={assist}
              onSelectSpace={(spaceId) => {
                setActiveHomeSpaceId(spaceId);
                setOverviewMode("tabs");
              }}
              onAddSpace={() => setLibraryOpen(true)}
            />
          ) : (
            activeSpace && (
              <>
                {activeSpace.viewTemplateId === "front-page" && (
                  <FrontPageView
                    data={data}
                    slotState={spacesState.frontPageSlots}
                    assist={assist}
                    onOpenSpace={(spaceId) => {
                      setActiveHomeSpaceId(spaceId);
                      setOverviewMode("tabs");
                    }}
                  />
                )}
                {activeSpace.viewTemplateId === "today-list" && (
                  <TodayListView data={data} assist={assist} />
                )}
                {activeSpace.viewTemplateId === "stage-board" && (
                  <StageBoardView data={data} assist={assist} />
                )}
                {activeSpace.viewTemplateId === "timeline-river" && (
                  <TimelineRiverView
                    data={data}
                    timelineDates={spacesState.timelineDates}
                    assist={assist}
                  />
                )}
                {activeSpace.viewTemplateId === "decision-stack" && (
                  <DecisionStackView data={data} assist={assist} />
                )}
                {activeSpace.viewTemplateId === "knowledge-grid" && (
                  <KnowledgeGridView data={data} assist={assist} />
                )}
                {activeSpace.viewTemplateId === "focused-editor" && (
                  <FocusedEditorView
                    spaceId={activeSpace.id}
                    spaceName={activeSpace.name}
                    data={data}
                    assist={assist}
                  />
                )}
              </>
            )
          )}

          {/* Canonical Home Widget Composition & Optional Setup Checklist */}
          <section
            aria-label="Canonical Home widgets"
            style={{
              marginTop: 8,
              paddingTop: 14,
              borderTop: "var(--ws-border-width) solid var(--ws-border)",
            }}
          >
            <div className="ws-meta-row" style={{ justifyContent: "space-between", marginBottom: showWidgets || showSetupChecklist ? 12 : 0 }}>
              <div className="ws-meta-row">
                <button
                  type="button"
                  className="ws-btn ws-btn-ghost"
                  aria-expanded={showWidgets}
                  onClick={() => setShowWidgets((v) => !v)}
                >
                  {showWidgets
                    ? `Hide workspace widgets (${regions.length})`
                    : `Show workspace widgets (${regions.length})`}
                </button>
                <button
                  type="button"
                  className="ws-btn ws-btn-ghost"
                  aria-expanded={showSetupChecklist}
                  onClick={() => setShowSetupChecklist((v) => !v)}
                >
                  {showSetupChecklist ? "Hide setup checklist" : "Setup checklist"}
                </button>
              </div>
              {showWidgets && (
                <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                  <label
                    htmlFor="home-add-module"
                    style={{ fontSize: 13, display: "flex", gap: 6, alignItems: "center" }}
                  >
                    Add widget
                    <select
                      id="home-add-module"
                      aria-label="Add widget module"
                      className="ws-select"
                      value={addModule}
                      onChange={(e) => setAddModule(e.target.value)}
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
                    className="ws-btn"
                    disabled={busyId !== null}
                    data-testid="home-add-widget"
                    aria-label="Add widget"
                    onClick={onAdd}
                  >
                    Add
                  </button>
                </div>
              )}
            </div>

            {showWidgets && (
              <CompositionRenderer
                scope={scope}
                regions={regions}
                sections={data.projections?.sections ?? []}
                busyId={busyId}
                configuringId={configuringId}
                onTogglePin={onTogglePin}
                onConfigure={(region) => setConfiguringId(region.id)}
                onConfigureSave={onConfigureSave}
                onConfigureCancel={() => setConfiguringId(null)}
                onMove={onMove}
                onResize={onResize}
                onRemove={onRemove}
                onOpen={onOpen}
              />
            )}
            {showSetupChecklist && (
              <div style={{ marginTop: 12 }}>
                <SetupChecklist />
              </div>
            )}
          </section>
        </>
      )}

      <TemplateLibraryModal open={libraryOpen} onClose={() => setLibraryOpen(false)} />
    </div>
  );
}
