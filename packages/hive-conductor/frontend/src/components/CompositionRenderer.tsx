// Shared composition renderer (#2554, #2555, #2806) — the one component that
// hosts widget instances for every composition host (Workspace Home and Project
// nested worksurfaces) with calm card chrome (subtle pin/lock toggle + single
// `⋯` overflow menu + contextual Expand/Inspect modes), Agent-picked adaptive
// controls, and the 12-column fixed/adaptive editing layout.

import { useCallback, useEffect, useRef, useState } from "react";
import { Maximize2, MoreHorizontal, PanelRightOpen, Pin } from "lucide-react";
import { ApiError, apiGet } from "../lib/api";
import type { HomeProjectionSection, HomeRegion } from "../lib/home";
import type { CompositionScope, WidgetData } from "../lib/composition";
import {
  checkHostedInstance,
  configFieldsFor,
  fixedPanelColSpan,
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
import { Card, Modal } from "./shared";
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
  }, [scope.host, scope.workspaceId, scope.projectId, scope.viewId, region.id, binding, enabled]);
  return { snapshot };
}

const controlButton = {
  fontFamily: "var(--mono)",
  fontSize: 12,
  padding: "4px 8px",
} as const;

function ConfigForm({
  instanceId,
  region,
  onSave,
  onCancel,
  onDraftChange,
}: {
  instanceId: string;
  region: HomeRegion;
  onSave: (config: Record<string, unknown>) => void;
  onCancel: () => void;
  onDraftChange?: (dirty: boolean) => void;
}) {
  const moduleId = region.module ?? "";
  const fields = configFieldsFor(moduleId);
  const [values, setValues] = useState<Record<string, unknown>>(() => {
    const initial: Record<string, unknown> = {};
    for (const field of fields) {
      initial[field.key] =
        region.config?.[field.key] !== undefined ? region.config[field.key] : field.default;
    }
    return initial;
  });

  if (fields.length === 0) {
    return (
      <p style={{ margin: "8px 0 0", fontSize: 12, color: "var(--pencil)" }}>
        This widget has no configuration.
      </p>
    );
  }
  return (
    <form
      aria-label={`Configure ${regionTitle(region)}`}
      onSubmit={(e) => {
        e.preventDefault();
        onDraftChange?.(false);
        onSave(values);
      }}
      style={{ margin: "8px 0 0", display: "grid", gap: 8 }}
    >
      {fields.map((field) => {
        const inputId = `cfg-${instanceId}-${field.key}`;
        if (field.kind === "number") {
          return (
            <label key={field.key} htmlFor={inputId} style={{ fontSize: 12 }}>
              {field.label}{" "}
              <input
                id={inputId}
                type="number"
                aria-label={field.label}
                min={field.min}
                max={field.max}
                value={String(values[field.key] ?? field.default)}
                onChange={(e) => {
                  onDraftChange?.(true);
                  setValues((prev) => ({ ...prev, [field.key]: Number(e.target.value) }));
                }}
              />
            </label>
          );
        }
        if (field.kind === "flag") {
          return (
            <label key={field.key} htmlFor={inputId} style={{ fontSize: 12, display: "flex", gap: 6 }}>
              <input
                id={inputId}
                type="checkbox"
                aria-label={field.label}
                checked={Boolean(values[field.key] ?? field.default)}
                onChange={(e) => {
                  onDraftChange?.(true);
                  setValues((prev) => ({ ...prev, [field.key]: e.target.checked }));
                }}
              />
              {field.label}
            </label>
          );
        }
        return (
          <label key={field.key} htmlFor={inputId} style={{ fontSize: 12, display: "grid", gap: 4 }}>
            {field.label}
            <textarea
              id={inputId}
              aria-label={field.label}
              maxLength={field.max_length}
              value={String(values[field.key] ?? "")}
              onChange={(e) => {
                onDraftChange?.(true);
                setValues((prev) => ({ ...prev, [field.key]: e.target.value }));
              }}
            />
          </label>
        );
      })}
      <div style={{ display: "flex", gap: 8 }}>
        <button type="submit" style={controlButton}>
          Save
        </button>
        <button
          type="button"
          style={controlButton}
          onClick={() => {
            onDraftChange?.(false);
            onCancel();
          }}
        >
          Cancel
        </button>
      </div>
    </form>
  );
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

function RegionBody({
  scope,
  region,
  sections,
  configuringId,
  onConfigureSave,
  onConfigureCancel,
  onDraftChange,
  onOpen,
}: {
  scope: CompositionScope;
  region: HomeRegion;
  sections: HomeProjectionSection[];
  configuringId: string | null;
  onConfigureSave: (region: HomeRegion, config: Record<string, unknown>) => void;
  onConfigureCancel: () => void;
  onDraftChange?: (dirty: boolean) => void;
  onOpen: (href: string) => void;
}) {
  const hosted = checkHostedInstance(region);
  const known = hosted.hosted;
  const resolvedModule = moduleForRegion(region);
  const isGitHubWidget = isGitHubWorksurfaceModule(resolvedModule);
  const title = regionTitle(region);
  const section = sectionFor(sections, region.kind);
  const status = section?.status ?? "empty";
  const items = section?.items ?? [];
  const bound = region.resource_type !== "none" && region.resource_id != null;

  return (
    <div className="worksurface-panel-well">
      {region.reason && (
        <p style={{ margin: "0 0 6px", fontSize: 12, color: "var(--pencil)" }}>{region.reason}</p>
      )}
      {!known && (
        <p
          style={{ margin: 0, color: "var(--pencil)", fontSize: 13 }}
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
          expandedInline={storedRepresentationFor(region) === "expanded"}
          onOpen={onOpen}
          onSnapshot={() => {}}
        />
      )}
      {known && (!bound || isGitHubWidget) && configuringId === region.id && (
        <ConfigForm
          instanceId={region.id}
          region={region}
          onSave={(config) => onConfigureSave(region, config)}
          onCancel={onConfigureCancel}
          onDraftChange={onDraftChange}
        />
      )}
      {known && !isGitHubWidget && !bound && configuringId !== region.id && (
        <>
          {moduleForRegion(region) === "note" &&
            (typeof region.config?.text === "string" && region.config.text.trim() ? (
              <p
                style={{ margin: 0, fontSize: 13, whiteSpace: "pre-wrap" }}
                data-testid="widget-note-text"
              >
                {region.config.text}
              </p>
            ) : (
              <p
                style={{ margin: 0, color: "var(--pencil)", fontSize: 13 }}
                data-testid="widget-note-empty"
              >
                Empty note — add text through Configure.
              </p>
            ))}
          {moduleForRegion(region) !== "note" && (
            <>
              {status === "unavailable" && (
                <p
                  style={{ margin: 0, color: "var(--pencil)", fontSize: 13 }}
                  data-testid={`home-section-${region.kind}-unavailable`}
                >
                  {section?.reason || "This projection is not available."}
                </p>
              )}
              {status === "empty" && (
                <p
                  style={{ margin: 0, color: "var(--pencil)", fontSize: 13 }}
                  data-testid={`home-section-${region.kind}-empty`}
                >
                  Nothing here yet.
                </p>
              )}
              {status === "ok" && items.length > 0 && (
                <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
                  {items.map((item) => (
                    <li key={`${item.resource_type}:${item.resource_id}`}>
                      <button
                        type="button"
                        onClick={() => onOpen(item.href)}
                        style={{
                          display: "block",
                          width: "100%",
                          textAlign: "left",
                          padding: "6px 8px",
                          border: "1px solid var(--line)",
                          background: "transparent",
                          cursor: "pointer",
                          fontSize: 13,
                        }}
                      >
                        {item.title}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
        </>
      )}
      {configuringId === region.id && bound && !isGitHubWidget && (
        <ConfigForm
          instanceId={region.id}
          region={region}
          onSave={(config) => onConfigureSave(region, config)}
          onCancel={onConfigureCancel}
          onDraftChange={onDraftChange}
        />
      )}
    </div>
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
  sizeLabel,
  onOpenSizeDialog,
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
  sizeLabel?: string;
  onOpenSizeDialog?: () => void;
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
              if (onOpenSizeDialog) onOpenSizeDialog();
              else onResize(region, isWide ? "1" : "2");
            }}
          >
            {sizeLabel ?? (isWide ? "Shrink width" : "Widen")}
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

/** Accessible keyboard + pointer resize separator (#2806).
 * Previews width locally during drag/ArrowKey navigation and commits ONCE on
 * release or Enter — never writing on pointermove. Escape restores. */
function ResizeSeparator({
  title,
  currentCols,
  minCols,
  maxCols,
  disabled,
  onPreview,
  onCommit,
  onCancel,
}: {
  title: string;
  currentCols: number;
  minCols: number;
  maxCols: number;
  disabled: boolean;
  onPreview: (cols: number) => void;
  onCommit: (cols: number) => void;
  onCancel: () => void;
}) {
  const dragStartRef = useRef<{ x: number; baseCols: number; latestCols: number } | null>(null);

  return (
    <button
      type="button"
      data-role="separator"
      aria-label={`Resize ${title} width (${currentCols} of ${maxCols} columns; use Left/Right arrows or drag)`}
      disabled={disabled}
      className="worksurface-resize-separator"
      data-testid="worksurface-resize-separator"
      onKeyDown={(e) => {
        if (disabled) return;
        if (e.key === "ArrowRight") {
          e.preventDefault();
          const next = Math.min(maxCols, currentCols + 1);
          onPreview(next);
          onCommit(next);
        } else if (e.key === "ArrowLeft") {
          e.preventDefault();
          const next = Math.max(minCols, currentCols - 1);
          onPreview(next);
          onCommit(next);
        } else if (e.key === "Escape") {
          e.preventDefault();
          onCancel();
        }
      }}
      onPointerDown={(e) => {
        if (disabled) return;
        e.currentTarget.setPointerCapture(e.pointerId);
        dragStartRef.current = { x: e.clientX, baseCols: currentCols, latestCols: currentCols };
      }}
      onPointerMove={(e) => {
        const drag = dragStartRef.current;
        if (!drag) return;
        const deltaCols = Math.round((e.clientX - drag.x) / 72);
        const clamped = Math.max(minCols, Math.min(maxCols, drag.baseCols + deltaCols));
        drag.latestCols = clamped;
        onPreview(clamped);
      }}
      onPointerUp={() => {
        const drag = dragStartRef.current;
        dragStartRef.current = null;
        if (drag && drag.latestCols !== drag.baseCols) {
          onCommit(drag.latestCols);
        } else {
          onCancel();
        }
      }}
      onPointerCancel={() => {
        dragStartRef.current = null;
        onCancel();
      }}
    >
      <span aria-hidden="true">&#8942;</span>
    </button>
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
  layoutMode = "grid",
  onResizeColumns,
  onAddAdaptiveSlot,
  onClearUnlockedAdaptive,
  onDraftChange,
  selectedInstanceId,
  onSelectInstance,
  mobileActivePane = "fixed",
  agentDrawerOpen = false,
  emptyFixedContent,
}: CompositionRendererProps) {
  const [overlay, setOverlay] = useState<WidgetOverlayState>(null);
  const [drafts, setDrafts] = useState<WidgetDraftMap>({});
  const [snapshots, setSnapshots] = useState<Record<string, WidgetDataSnapshot>>({});
  const [previewCols, setPreviewCols] = useState<Record<string, number>>({});
  const [sizeDialogRegion, setSizeDialogRegion] = useState<HomeRegion | null>(null);
  const [sizeDialogValue, setSizeDialogValue] = useState<number>(6);
  const [draggedId, setDraggedId] = useState<string | null>(null);
  const [dropTargetId, setDropTargetId] = useState<string | null>(null);

  useEffect(() => {
    if (!draggedId) return;
    const onEscape = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setDraggedId(null);
        setDropTargetId(null);
      }
    };
    window.addEventListener("keydown", onEscape);
    return () => window.removeEventListener("keydown", onEscape);
  }, [draggedId]);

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

  if (layoutMode !== "worksurface") {
    return (
      <>
        <div className="composition-grid" data-testid="home-regions">
          {regions.map((region, index) => {
            // A module/version/representation this build does not host renders
            // an honest unavailable state below; the title falls back to the raw
            // module id. Legacy rows without module identity keep the fallback.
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

  // 12-column fixed/adaptive worksurface split (#2806)
  const fixedRegions = regions.filter((r) => r.slot_role !== "adaptive");
  const adaptiveRegions = regions.filter((r) => r.slot_role === "adaptive");
  const slots: [HomeRegion | null, HomeRegion | null] = [null, null];
  const unslottedAdaptive: HomeRegion[] = [];
  for (const reg of adaptiveRegions) {
    if (reg.adaptive_slot === 0 && slots[0] === null) slots[0] = reg;
    else if (reg.adaptive_slot === 1 && slots[1] === null) slots[1] = reg;
    else unslottedAdaptive.push(reg);
  }
  for (const reg of unslottedAdaptive) {
    if (slots[0] === null) slots[0] = reg;
    else if (slots[1] === null) slots[1] = reg;
  }
  const lockedAdaptiveCount = slots.filter((s) => s?.pinned).length;
  const hasUnlockedAdaptive = slots.some((s) => s !== null && !s.pinned);

  const commitCols = (region: HomeRegion, nextCols: number) => {
    setPreviewCols((prev) => {
      const copy = { ...prev };
      delete copy[region.id];
      return copy;
    });
    if (onResizeColumns) {
      onResizeColumns(region, nextCols);
    } else {
      onResize(region, nextCols >= 7 ? "2" : "1");
    }
  };

  return (
    <>
      <div
        className={`worksurface-split-grid${agentDrawerOpen ? " drawer-open" : ""}`}
        data-testid="worksurface-split-grid"
        data-mobile-pane={mobileActivePane}
      >
        {/* 9-column fixed main editing area */}
        <div
          className={`worksurface-fixed-area${mobileActivePane === "adaptive" ? " mobile-hidden" : ""}`}
          data-testid="worksurface-fixed-area"
          aria-label="Fixed editing panels"
        >
          {fixedRegions.map((region, fixedIdx) => {
            const globalIdx = regions.findIndex((r) => r.id === region.id);
            const title = regionTitle(region);
            const minCols = Math.max(1, Math.min(9, region.min_cols ?? 2));
            const cols = previewCols[region.id] ?? fixedPanelColSpan(region, fixedIdx);
            const canMoveBefore = globalIdx > 0;
            const canMoveAfter = globalIdx >= 0 && globalIdx < regions.length - 1;
            const isSelected = selectedInstanceId === region.id;
            const isDropTarget = dropTargetId === region.id && draggedId !== region.id;

            return (
              <section
                key={region.id}
                className={`worksurface-panel${isSelected ? " selected" : ""}${isDropTarget ? " drop-preview" : ""}`}
                style={{ gridColumn: `span ${cols}` }}
                data-testid="composition-instance"
                data-instance-module={region.module ?? undefined}
                data-instance-id={region.id}
                data-slot-role="fixed"
                data-col-span={cols}
              >
                {draggedId && draggedId !== region.id && (
                  <button
                    type="button"
                    className="worksurface-drop-banner"
                    onDragOver={(e) => {
                      e.preventDefault();
                      setDropTargetId(region.id);
                    }}
                    onDragLeave={() => {
                      if (dropTargetId === region.id) setDropTargetId(null);
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      const sourceId = draggedId;
                      setDraggedId(null);
                      setDropTargetId(null);
                      const sourceRegion = regions.find((r) => r.id === sourceId);
                      if (sourceRegion && globalIdx >= 0) {
                        onMove(sourceRegion, globalIdx);
                      }
                    }}
                    onClick={() => {
                      const sourceRegion = regions.find((r) => r.id === draggedId);
                      setDraggedId(null);
                      setDropTargetId(null);
                      if (sourceRegion && globalIdx >= 0) {
                        onMove(sourceRegion, globalIdx);
                      }
                    }}
                  >
                    Drop here (position {globalIdx + 1}) — Escape to cancel
                  </button>
                )}
                <div className="worksurface-panel-head">
                  <div className="worksurface-panel-title-group">
                    <button
                      type="button"
                      className="worksurface-drag-handle"
                      draggable={busyId !== region.id}
                      disabled={busyId === region.id}
                      aria-label={`Drag ${title} to reorder (Escape cancels)`}
                      title="Drag panel to reorder"
                      onDragStart={() => setDraggedId(region.id)}
                      onDragEnd={() => {
                        setDraggedId(null);
                        setDropTargetId(null);
                      }}
                    >
                      &#8942;&#8942;
                    </button>
                    <h2 className="worksurface-panel-title">{title}</h2>
                    <span className="worksurface-role-badge">
                      {region.pinned ? "◆ Fixed · Locked" : "◇ Fixed"}
                    </span>
                  </div>
                  <div className="worksurface-panel-controls">
                    <button
                      type="button"
                      className="worksurface-ctrl-btn"
                      disabled={busyId === region.id}
                      aria-pressed={region.pinned}
                      aria-label={region.pinned ? `Unlock ${title}` : `Lock ${title}`}
                      data-action="pin"
                      onFocus={() => onSelectInstance?.(region.id)}
                      onClick={() => onTogglePin(region)}
                    >
                      {region.pinned ? "◆ Unlock" : "◇ Lock"}
                    </button>
                    <WidgetOverflowMenu
                      region={region}
                      title={title}
                      index={globalIdx}
                      hasPrev={canMoveBefore}
                      hasNext={canMoveAfter}
                      isWide={cols >= 7}
                      busy={busyId === region.id}
                      onMove={onMove}
                      onResize={onResize}
                      sizeLabel={`Size (${cols}/9)`}
                      onOpenSizeDialog={() => {
                        setSizeDialogRegion(region);
                        setSizeDialogValue(cols);
                      }}
                      onConfigure={onConfigure}
                      onRemove={onRemove}
                    />
                    <ResizeSeparator
                      title={title}
                      currentCols={cols}
                      minCols={minCols}
                      maxCols={9}
                      disabled={busyId === region.id}
                      onPreview={(c) => setPreviewCols((prev) => ({ ...prev, [region.id]: c }))}
                      onCommit={(c) => commitCols(region, c)}
                      onCancel={() =>
                        setPreviewCols((prev) => {
                          const copy = { ...prev };
                          delete copy[region.id];
                          return copy;
                        })
                      }
                    />
                  </div>
                </div>
                <RegionBody
                  scope={scope}
                  region={region}
                  sections={sections}
                  configuringId={configuringId}
                  onConfigureSave={onConfigureSave}
                  onConfigureCancel={onConfigureCancel}
                  onDraftChange={onDraftChange}
                  onOpen={onOpen}
                />
              </section>
            );
          })}
          {fixedRegions.length === 0 &&
            (emptyFixedContent ?? (
              <div className="worksurface-empty-fixed" data-testid="project-composition-empty">
                <p className="muted" style={{ margin: 0 }}>
                  No fixed panels in this view yet — add a widget above to begin arranging this worksurface.
                </p>
              </div>
            ))}
        </div>

        {/* 3-column purple-tinted Agent adaptive rail with 2 bounded slots */}
        <aside
          className={`worksurface-agent-rail${mobileActivePane === "fixed" ? " mobile-hidden" : ""}${agentDrawerOpen ? " open" : ""}`}
          aria-label="Agent adaptive space"
          data-testid="worksurface-agent-rail"
        >
          <div className="worksurface-agent-rail-head">
            <h2 className="worksurface-agent-title">&#10022; Agent space</h2>
            <span className="worksurface-lock-counter" data-testid="adaptive-lock-counter">
              {lockedAdaptiveCount}/2 locked
            </span>
          </div>
          <p className="worksurface-agent-hint">
            Adaptive tools land here without moving your fixed panels. Lock a slot to protect it from Agent updates.
          </p>
          {hasUnlockedAdaptive && onClearUnlockedAdaptive && (
            <button
              type="button"
              className="worksurface-ctrl-btn worksurface-clear-btn"
              disabled={busyId !== null}
              data-testid="clear-unlocked-adaptive"
              onClick={onClearUnlockedAdaptive}
            >
              Clear unlocked
            </button>
          )}
          {lockedAdaptiveCount === 2 && (
            <p className="worksurface-full-notice" role="status" data-testid="adaptive-slots-full">
              Both adaptive slots are locked. Unlock a slot or switch to another view before placing more adaptive tools.
            </p>
          )}
          <div className="worksurface-adaptive-slots">
            {slots.map((slotRegion, slotIdx) => {
              const slotLabel = `Adaptive 0${slotIdx + 1}`;
              if (!slotRegion) {
                return (
                  <section
                    key={`empty-slot-${slotIdx}`}
                    className="worksurface-adaptive-slot empty"
                    data-testid={`adaptive-slot-${slotIdx}`}
                    aria-label={slotLabel}
                  >
                    <span className="worksurface-slot-kicker">{slotLabel}</span>
                    <p className="worksurface-slot-placeholder">
                      Ready for an adaptive tool or collection.
                    </p>
                    {onAddAdaptiveSlot && (
                      <button
                        type="button"
                        className="worksurface-suggest-btn"
                        disabled={busyId !== null}
                        data-testid={`adaptive-slot-add-${slotIdx}`}
                        onClick={() => onAddAdaptiveSlot(slotIdx)}
                      >
                        + Place selected widget here
                      </button>
                    )}
                  </section>
                );
              }
              const title = regionTitle(slotRegion);
              return (
                <section
                  key={slotRegion.id}
                  className={`worksurface-adaptive-slot filled${slotRegion.pinned ? " locked" : ""}`}
                  data-testid="composition-instance"
                  data-adaptive-slot={slotIdx}
                  data-instance-module={slotRegion.module ?? undefined}
                  data-instance-id={slotRegion.id}
                  data-slot-role="adaptive"
                >
                  <div className="worksurface-panel-head">
                    <div className="worksurface-panel-title-group">
                      <span className="worksurface-slot-kicker">{slotLabel}</span>
                      <h3 className="worksurface-panel-title">{title}</h3>
                    </div>
                    <div className="worksurface-panel-controls">
                      <button
                        type="button"
                        className={`worksurface-lock-btn${slotRegion.pinned ? " locked" : ""}`}
                        disabled={busyId === slotRegion.id}
                        aria-pressed={slotRegion.pinned}
                        aria-label={slotRegion.pinned ? `Unlock ${title}` : `Lock ${title}`}
                        data-action="pin"
                        onFocus={() => onSelectInstance?.(slotRegion.id)}
                        onClick={() => onTogglePin(slotRegion)}
                      >
                        {slotRegion.pinned ? "◆ Unlock" : "◇ Lock"}
                      </button>
                      <button
                        type="button"
                        className="worksurface-ctrl-btn"
                        disabled={busyId === slotRegion.id}
                        data-action="configure"
                        onClick={() => onConfigure(slotRegion)}
                      >
                        Configure
                      </button>
                      {!slotRegion.pinned && (
                        <button
                          type="button"
                          className="worksurface-ctrl-btn"
                          disabled={busyId === slotRegion.id}
                          aria-label={`Remove ${title}`}
                          data-action="remove"
                          onClick={() => onRemove(slotRegion)}
                        >
                          &#x2715;
                        </button>
                      )}
                    </div>
                  </div>
                  {slotRegion.temporary && !slotRegion.pinned && (
                    <p className="worksurface-temp-tag">
                      Temporary suggestion — Lock to keep on this view.
                    </p>
                  )}
                  <RegionBody
                    scope={scope}
                    region={slotRegion}
                    sections={sections}
                    configuringId={configuringId}
                    onConfigureSave={onConfigureSave}
                    onConfigureCancel={onConfigureCancel}
                    onDraftChange={onDraftChange}
                    onOpen={onOpen}
                  />
                </section>
              );
            })}
          </div>
        </aside>
      </div>

      <Modal
        open={sizeDialogRegion !== null}
        onClose={() => setSizeDialogRegion(null)}
        title={sizeDialogRegion ? `Resize ${regionTitle(sizeDialogRegion)}` : "Resize panel"}
        description="Choose how many of the 9 main editing columns this fixed panel spans."
      >
        {sizeDialogRegion && (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const target = sizeDialogRegion;
              setSizeDialogRegion(null);
              commitCols(target, sizeDialogValue);
            }}
            style={{ display: "grid", gap: 12 }}
          >
            <label htmlFor="worksurface-numeric-cols" style={{ fontSize: 13 }}>
              Columns ({Math.max(1, sizeDialogRegion.min_cols ?? 2)}–9)
              <input
                id="worksurface-numeric-cols"
                aria-label="Panel width in columns"
                type="number"
                min={Math.max(1, sizeDialogRegion.min_cols ?? 2)}
                max={9}
                value={sizeDialogValue}
                onChange={(e) => setSizeDialogValue(Number(e.target.value))}
                style={{ marginLeft: 10, width: 72, padding: "4px 8px" }}
              />
            </label>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              {[3, 6, 9].map((preset) => {
                const minC = Math.max(1, sizeDialogRegion.min_cols ?? 2);
                return (
                  <button
                    key={preset}
                    type="button"
                    disabled={preset < minC}
                    className="worksurface-ctrl-btn"
                    onClick={() => setSizeDialogValue(preset)}
                  >
                    {preset === 3 ? "3 cols (Library)" : preset === 6 ? "6 cols (Preview)" : "9 cols (Full editor)"}
                  </button>
                );
              })}
            </div>
            <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
              <button
                type="button"
                className="worksurface-ctrl-btn"
                onClick={() => setSizeDialogRegion(null)}
              >
                Cancel
              </button>
              <button type="submit" className="worksurface-primary-btn">
                Apply size
              </button>
            </div>
          </form>
        )}
      </Modal>
    </>
  );
}
