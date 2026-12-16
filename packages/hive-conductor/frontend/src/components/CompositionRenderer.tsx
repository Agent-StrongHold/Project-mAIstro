// Shared composition renderer (#2554, #2555) — hosts widget instances across
// Workspace Home and Project hosts with calm, quiet card chrome (title +
// subtle pin toggle + single `⋯` overflow menu + contextual Expand/Inspect
// modes) and Agent-picked Pin / Not-this adaptive controls.

import { useCallback, useEffect, useRef, useState } from "react";
import { Maximize2, MoreHorizontal, PanelRightOpen, Pin } from "lucide-react";
import { ApiError, apiGet } from "../lib/api";
import type { HomeProjectionSection, HomeRegion } from "../lib/home";
import type { CompositionScope, WidgetData } from "../lib/composition";
import {
  checkHostedInstance,
  moduleForRegion,
  regionTitle,
  representationLabel,
  storedRepresentationFor,
  widgetDataPath,
} from "../lib/composition";
import {
  bindingKeyFor,
  clearConfigDraft,
  isBoundRegion,
  isGoalViewData,
  itemKeyFor,
  toggleOverlayMode,
  updateDraftMap,
  visibleSectionItems,
} from "../lib/widgetModes";
import type {
  CompositionRendererProps,
  WidgetDataSnapshot,
  WidgetDraftMap,
  WidgetOverlayState,
} from "../lib/widgetModes";
import { GoalRunInspector } from "./goals/GoalInspector";
import { isGitHubWorksurfaceModule } from "../lib/githubWorksurface";
import { GitHubWorksurfaceWidget } from "./GitHubWorksurfaceWidget";
import { Card } from "./shared";
import { WidgetConfigForm, WidgetModeHost } from "./WidgetModeHost";
import "../styles/widget-modes.css";

function sectionFor(sections: HomeProjectionSection[], kind: string): HomeProjectionSection | null {
  return sections.find((s) => s.kind === kind) ?? null;
}

function useWidgetData(
  scope: CompositionScope,
  region: HomeRegion,
  enabled: boolean,
  onSnapshot?: (instanceId: string, next: WidgetDataSnapshot) => void,
): { snapshot: WidgetDataSnapshot } {
  const [snapshot, setSnapshot] = useState<WidgetDataSnapshot>(null);
  const binding = bindingKeyFor(region);
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiGet<WidgetData>(widgetDataPath(scope, region.id))
      .then((next) => {
        if (!alive) return;
        const resolved = { binding, data: next };
        setSnapshot(resolved);
        onSnapshot?.(region.id, resolved);
      })
      .catch((e) => {
        if (!alive) return;
        const resolved = {
          binding,
          failed: e instanceof ApiError ? e.message : "Couldn't load this widget's data.",
        };
        setSnapshot(resolved);
        onSnapshot?.(region.id, resolved);
      });
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope.host, scope.workspaceId, scope.projectId, region.id, binding, enabled]);
  return { snapshot };
}

function BoundInstanceBody({
  scope,
  region,
  title,
  expandedInline,
  onOpen,
  onSnapshot,
}: {
  scope: CompositionScope;
  region: HomeRegion;
  title: string;
  expandedInline: boolean;
  onOpen: (href: string) => void;
  onSnapshot: (instanceId: string, next: WidgetDataSnapshot) => void;
}) {
  const { snapshot } = useWidgetData(scope, region, true, onSnapshot);
  const binding = bindingKeyFor(region);
  if (snapshot?.failed != null && snapshot.binding === binding) {
    return (
      <p style={{ margin: 0, color: "var(--muted)", fontSize: 13 }} data-testid="widget-offline">
        {snapshot.failed}
      </p>
    );
  }
  if (!snapshot || snapshot.binding !== binding || !snapshot.data) {
    return (
      <p style={{ margin: 0, color: "var(--muted)", fontSize: 13 }} data-testid="widget-loading">
        Loading&#8230;
      </p>
    );
  }
  const data = snapshot.data;
  if (data.status === "ok") {
    return (
      <div style={{ display: "grid", gap: 8 }}>
        <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
          <li style={{ fontSize: 13 }} data-testid="widget-ok">
            {title}
            <span style={{ display: "block", color: "var(--muted)", fontSize: 12 }}>
              {region.resource_type} · {region.resource_id}
            </span>
          </li>
        </ul>
        {expandedInline && region.resource_type === "goal" && isGoalViewData(data.data) && (
          <GoalRunInspector
            view={data.data}
            onOpenRun={(runId) => onOpen(`/dag-runs?run=${encodeURIComponent(runId)}`)}
          />
        )}
      </div>
    );
  }
  const testid = `widget-${data.status}`;
  const message =
    data.status === "denied"
      ? data.reason || "This resource is missing or not visible to you."
      : data.status === "unsupported"
        ? data.reason || "This widget does not bind a resource."
        : data.reason || "This widget's data is not available right now.";
  return (
    <p style={{ margin: 0, color: "var(--muted)", fontSize: 13 }} data-testid={testid}>
      {message}
    </p>
  );
}

function WidgetOverflowMenu({
  region,
  title,
  index,
  hasPrev,
  hasNext,
  isWide,
  busy,
  onMove,
  onResize,
  onConfigure,
  onRemove,
}: {
  region: HomeRegion;
  title: string;
  index: number;
  hasPrev: boolean;
  hasNext: boolean;
  isWide: boolean;
  busy: boolean;
  onMove: (region: HomeRegion, position: number) => void;
  onResize: (region: HomeRegion, size: string) => void;
  onConfigure: (region: HomeRegion) => void;
  onRemove: (region: HomeRegion) => void;
}) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (event: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div className="widget-overflow-wrap" ref={wrapRef}>
      <button
        type="button"
        className="widget-icon-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`More actions for ${title}`}
        title="Widget actions"
        disabled={busy}
        onClick={() => setOpen((v) => !v)}
      >
        <MoreHorizontal size={15} strokeWidth={1.8} aria-hidden="true" />
      </button>
      {open && (
        <div className="widget-overflow-menu" role="menu" aria-label={`${title} actions`}>
          <button
            type="button"
            role="menuitem"
            className="chrome-menu-item"
            disabled={busy || !hasPrev}
            data-action="move-up"
            onClick={() => {
              setOpen(false);
              onMove(region, index - 1);
            }}
          >
            Move earlier
          </button>
          <button
            type="button"
            role="menuitem"
            className="chrome-menu-item"
            disabled={busy || !hasNext}
            data-action="move-down"
            onClick={() => {
              setOpen(false);
              onMove(region, index + 1);
            }}
          >
            Move later
          </button>
          <button
            type="button"
            role="menuitem"
            className="chrome-menu-item"
            disabled={busy}
            data-action="resize"
            onClick={() => {
              setOpen(false);
              onResize(region, isWide ? "1" : "2");
            }}
          >
            {isWide ? "Shrink width" : "Widen"}
          </button>
          <button
            type="button"
            role="menuitem"
            className="chrome-menu-item"
            disabled={busy}
            data-action="configure"
            onClick={() => {
              setOpen(false);
              onConfigure(region);
            }}
          >
            Configure
          </button>
          <div className="chrome-menu-sep" role="separator" />
          <button
            type="button"
            role="menuitem"
            className="chrome-menu-item chrome-menu-item-danger"
            disabled={busy}
            data-action="remove"
            onClick={() => {
              setOpen(false);
              onRemove(region);
            }}
          >
            Remove
          </button>
        </div>
      )}
    </div>
  );
}

export function CompositionRenderer({
  scope,
  regions,
  sections,
  busyId,
  configuringId,
  onTogglePin,
  onConfigure,
  onConfigureSave,
  onConfigureCancel,
  onMove,
  onResize,
  onRemove,
  onDismiss,
  onOpen,
  onPersistRepresentation,
}: CompositionRendererProps & { onDismiss?: (region: HomeRegion) => void }) {
  const [overlay, setOverlay] = useState<WidgetOverlayState>(null);
  const [drafts, setDrafts] = useState<WidgetDraftMap>({});
  const [snapshots, setSnapshots] = useState<Record<string, WidgetDataSnapshot>>({});

  const recordSnapshot = useCallback((instanceId: string, next: WidgetDataSnapshot) => {
    setSnapshots((prev) => ({ ...prev, [instanceId]: next }));
  }, []);

  const activeRegion = overlay
    ? regions.find((r) => r.id === overlay.instanceId) ?? null
    : null;
  const activeOverlay = activeRegion && overlay ? overlay : null;

  const handleSaveConfig = useCallback(
    (region: HomeRegion, config: Record<string, unknown>) => {
      setDrafts((prev) => clearConfigDraft(prev, region.id));
      onConfigureSave(region, config);
    },
    [onConfigureSave],
  );

  const handleCancelConfig = useCallback(
    (regionId: string) => {
      setDrafts((prev) => clearConfigDraft(prev, regionId));
      onConfigureCancel();
    },
    [onConfigureCancel],
  );

  return (
    <>
      <div className="composition-grid" data-testid="home-regions">
        {regions.map((region, index) => {
          const hosted = checkHostedInstance(region);
          const known = hosted.hosted;
          const resolvedModule = moduleForRegion(region);
          const isGitHubWidget = isGitHubWorksurfaceModule(resolvedModule);
          const title = regionTitle(region);
          const section = sectionFor(sections, region.kind);
          const status = section?.status ?? "empty";
          const storedRep = storedRepresentationFor(region);
          const expandedInline = known && storedRep === "expanded";
          const items = visibleSectionItems(section?.items ?? [], region.config, storedRep);
          const isWide = region.size === "2";
          const hasPrev = index > 0;
          const hasNext = index < regions.length - 1;
          const bound = isBoundRegion(region);
          const isExpandedOpen =
            activeOverlay?.instanceId === region.id && activeOverlay.mode === "expanded";
          const isInspectorOpen =
            activeOverlay?.instanceId === region.id && activeOverlay.mode === "inspector";
          const draft = drafts[region.id];

          return (
            <div
              key={region.id}
              className={expandedInline ? "widget-instance--expanded-inline" : undefined}
              style={!expandedInline && isWide ? { gridColumn: "span 2" } : undefined}
              data-testid="composition-instance"
              data-instance-module={region.module ?? undefined}
              data-instance-id={region.id}
              data-instance-representation={storedRep}
            >
              <Card className="widget-card">
                <div className="widget-card-header">
                  <div className="widget-card-title-group">
                    <h3 className="widget-card-title">{title}</h3>
                    {region.pinned && (
                      <span className="widget-status-pill">Pinned</span>
                    )}
                    {known && storedRep !== "compact" && (
                      <span
                        className="widget-mode-pill"
                        data-testid={`widget-representation-badge-${region.id}`}
                      >
                        {representationLabel(storedRep)}
                      </span>
                    )}
                  </div>
                  <div className="widget-card-controls">
                    {known && (
                      <>
                        <button
                          type="button"
                          className={`widget-icon-btn${isExpandedOpen ? " active" : ""}`}
                          aria-label={`Expand ${title}`}
                          aria-expanded={isExpandedOpen}
                          title={`Expand ${title}`}
                          data-action="expand"
                          data-testid={`widget-expand-${region.id}`}
                          onClick={() =>
                            setOverlay((cur) => toggleOverlayMode(cur, region.id, "expanded"))
                          }
                        >
                          <Maximize2 size={14} strokeWidth={1.8} aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          className={`widget-icon-btn${isInspectorOpen ? " active" : ""}`}
                          aria-label={`Inspect ${title}`}
                          aria-expanded={isInspectorOpen}
                          title={`Inspect ${title}`}
                          data-action="inspect"
                          data-testid={`widget-inspect-${region.id}`}
                          onClick={() =>
                            setOverlay((cur) => toggleOverlayMode(cur, region.id, "inspector"))
                          }
                        >
                          <PanelRightOpen size={14} strokeWidth={1.8} aria-hidden="true" />
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      className={`widget-icon-btn${region.pinned ? " active" : ""}`}
                      disabled={busyId === region.id}
                      aria-pressed={region.pinned}
                      aria-label={region.pinned ? `Unpin ${title}` : `Pin ${title}`}
                      title={region.pinned ? "Unpin widget" : "Pin widget"}
                      data-action="pin"
                      onClick={() => onTogglePin(region)}
                    >
                      <Pin size={14} strokeWidth={1.8} aria-hidden="true" />
                    </button>
                    <WidgetOverflowMenu
                      region={region}
                      title={title}
                      index={index}
                      hasPrev={hasPrev}
                      hasNext={hasNext}
                      isWide={isWide}
                      busy={busyId === region.id}
                      onMove={onMove}
                      onResize={onResize}
                      onConfigure={onConfigure}
                      onRemove={(target) => {
                        if (overlay?.instanceId === target.id) setOverlay(null);
                        onRemove(target);
                      }}
                    />
                  </div>
                </div>

                {!region.pinned && (
                  <div className="widget-adaptive-bar" data-testid="widget-agent-picked">
                    <div className="widget-adaptive-meta">
                      <span className="widget-agent-picked-badge">Agent picked</span>
                      <span className="widget-agent-picked-reason">
                        {region.reason || "Adaptive slot — pin to keep it in place"}
                      </span>
                    </div>
                    <div className="widget-adaptive-actions">
                      <button
                        type="button"
                        className="widget-adaptive-btn widget-adaptive-btn-pin"
                        data-action="adaptive-pin"
                        disabled={busyId === region.id}
                        onClick={() => onTogglePin(region)}
                      >
                        Pin
                      </button>
                      <button
                        type="button"
                        className="widget-adaptive-btn widget-adaptive-btn-dismiss"
                        data-action="not-this"
                        data-testid="widget-not-this"
                        disabled={busyId === region.id}
                        onClick={() => {
                          if (overlay?.instanceId === region.id) setOverlay(null);
                          if (onDismiss) onDismiss(region);
                          else onRemove(region);
                        }}
                      >
                        Not this
                      </button>
                    </div>
                  </div>
                )}

                {region.pinned && region.reason && (
                  <p style={{ margin: "0 0 8px", fontSize: 12, color: "var(--muted)" }}>
                    {region.reason}
                  </p>
                )}

                {!known && (
                  <p
                    style={{ margin: 0, color: "var(--muted)", fontSize: 13 }}
                    data-testid="widget-unknown-module"
                  >
                    This widget is not available in this build: {hosted.reason}.
                  </p>
                )}

                {known && isGitHubWidget && configuringId !== region.id && (
                  <GitHubWorksurfaceWidget
                    scope={scope}
                    region={region}
                    moduleId={resolvedModule}
                  />
                )}

                {known && !isGitHubWidget && bound && (
                  <BoundInstanceBody
                    scope={scope}
                    region={region}
                    title={title}
                    expandedInline={expandedInline}
                    onOpen={onOpen}
                    onSnapshot={recordSnapshot}
                  />
                )}

                {known && (!bound || isGitHubWidget) && configuringId === region.id && (
                  <WidgetConfigForm
                    instanceId={region.id}
                    region={region}
                    title={title}
                    draftValues={draft?.configDraft}
                    onDraftChange={(values) =>
                      setDrafts((cur) => updateDraftMap(cur, region.id, { configDraft: values }))
                    }
                    onSave={(config) => handleSaveConfig(region, config)}
                    onCancel={() => handleCancelConfig(region.id)}
                  />
                )}

                {known && !isGitHubWidget && !bound && configuringId !== region.id && (
                  <>
                    {moduleForRegion(region) === "note" &&
                      (typeof region.config?.text === "string" && region.config.text.trim() ? (
                        <p
                          style={{ margin: 0, fontSize: 14, lineHeight: 1.5, whiteSpace: "pre-wrap" }}
                          data-testid="widget-note-text"
                        >
                          {region.config.text}
                        </p>
                      ) : (
                        <button
                          type="button"
                          className="widget-note-placeholder"
                          data-testid="widget-note-empty"
                          onClick={() => onConfigure(region)}
                        >
                          Add a note&#8230;
                        </button>
                      ))}
                    {moduleForRegion(region) !== "note" && (
                      <>
                        {status === "unavailable" && (
                          <p
                            style={{ margin: 0, color: "var(--muted)", fontSize: 13 }}
                            data-testid={`home-section-${region.kind}-unavailable`}
                          >
                            {section?.reason || "This projection is not available."}
                          </p>
                        )}
                        {status === "empty" && (
                          <p
                            style={{ margin: 0, color: "var(--muted)", fontSize: 13 }}
                            data-testid={`home-section-${region.kind}-empty`}
                          >
                            Nothing here yet.
                          </p>
                        )}
                        {status === "ok" && items.length > 0 && (
                          <ul className="widget-item-list">
                            {items.map((item) => {
                              const key = itemKeyFor(item);
                              return (
                                <li key={key}>
                                  <button
                                    type="button"
                                    className="widget-item-row"
                                    onClick={() => {
                                      setDrafts((cur) =>
                                        updateDraftMap(cur, region.id, { selectedItemKey: key }),
                                      );
                                      onOpen(item.href);
                                    }}
                                  >
                                    <span>{item.title}</span>
                                    {expandedInline && (
                                      <span
                                        style={{
                                          display: "block",
                                          fontSize: 12,
                                          fontFamily: "var(--font-mono)",
                                          color: "var(--muted)",
                                        }}
                                      >
                                        {item.resource_type} · {item.resource_id}
                                        {item.updated_at ? ` · ${item.updated_at}` : ""}
                                      </span>
                                    )}
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </>
                    )}
                  </>
                )}

                {configuringId === region.id && bound && !isGitHubWidget && (
                  <WidgetConfigForm
                    instanceId={region.id}
                    region={region}
                    title={title}
                    draftValues={draft?.configDraft}
                    onDraftChange={(values) =>
                      setDrafts((cur) => updateDraftMap(cur, region.id, { configDraft: values }))
                    }
                    onSave={(config) => handleSaveConfig(region, config)}
                    onCancel={() => handleCancelConfig(region.id)}
                  />
                )}
              </Card>
            </div>
          );
        })}
      </div>

      {activeOverlay && activeRegion && (
        <WidgetModeHost
          scope={scope}
          region={activeRegion}
          title={regionTitle(activeRegion)}
          mode={activeOverlay.mode}
          section={sectionFor(sections, activeRegion.kind)}
          snapshot={snapshots[activeRegion.id] ?? null}
          busy={busyId === activeRegion.id}
          configuring={configuringId === activeRegion.id}
          draft={drafts[activeRegion.id]}
          onClose={() => setOverlay(null)}
          onSwitchMode={(nextMode) =>
            setOverlay({ instanceId: activeRegion.id, mode: nextMode })
          }
          onOpen={onOpen}
          onSelectItem={(itemKey) =>
            setDrafts((cur) =>
              updateDraftMap(cur, activeRegion.id, { selectedItemKey: itemKey }),
            )
          }
          onStartConfigure={() => onConfigure(activeRegion)}
          onDraftChange={(values) =>
            setDrafts((cur) =>
              updateDraftMap(cur, activeRegion.id, { configDraft: values }),
            )
          }
          onConfigureSave={(config) => handleSaveConfig(activeRegion, config)}
          onConfigureCancel={() => handleCancelConfig(activeRegion.id)}
          onPersistRepresentation={
            onPersistRepresentation
              ? (rep) => onPersistRepresentation(activeRegion, rep)
              : undefined
          }
        />
      )}
    </>
  );
}
