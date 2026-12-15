// Shared composition renderer (#2554, #2806) — the one component that hosts
// widget instances for every composition host (Workspace Home and Project
// nested worksurfaces). It owns the per-instance honest states and the
// 12-column fixed/adaptive editing layout, never domain data:
//
// - a region names a module (stored, or the kind's default for legacy rows);
//   a module this build does not host renders an honest "not available"
//   state, never a stand-in widget;
// - an instance bound to a canonical resource reads its data through the
//   backend's named canonical read (`widget-data`), which answers ok /
//   denied / unavailable / unsupported — the renderer displays exactly that
//   state and invents nothing;
// - Lock maps directly to the existing protected pin invariant (`pinned=true`),
//   never a weaker agent-movable pin (#2806 AC3);
// - Responsive arrangement (12-col desktop, drawer tablet, single-pane mobile)
//   is ephemeral UI/CSS state: viewport resize never fires a durable write.

import { type ReactNode, useEffect, useRef, useState } from "react";
import { Lock, MoreHorizontal, Pin, Unlock } from "lucide-react";
import { ApiError, apiGet } from "../lib/api";
import type { HomeProjectionSection, HomeRegion } from "../lib/home";
import type { CompositionScope, WidgetData } from "../lib/composition";
import {
  checkHostedInstance,
  configFieldsFor,
  fixedPanelColSpan,
  moduleForRegion,
  regionTitle,
  widgetDataPath,
} from "../lib/composition";
import { isGitHubWorksurfaceModule } from "../lib/githubWorksurface";
import type { WidgetOverlayMode } from "../lib/widgetModes";
import { GitHubWorksurfaceWidget } from "./GitHubWorksurfaceWidget";
import { WidgetModeHost } from "./WidgetModeHost";
import { Card, Modal } from "./shared";

function sectionFor(sections: HomeProjectionSection[], kind: string): HomeProjectionSection | null {
  return sections.find((s) => s.kind === kind) ?? null;
}

/** One bound instance's data, fetched from the named canonical read. The
 * fetch is keyed to the binding: a re-bound instance renders its loading
 * state until the matching answer arrives, and no stale content is shown. */
function useWidgetData(
  scope: CompositionScope,
  region: HomeRegion,
  enabled: boolean
): { snapshot: { binding: string; data?: WidgetData; failed?: string } | null } {
  const [snapshot, setSnapshot] = useState<{
    binding: string;
    data?: WidgetData;
    failed?: string;
  } | null>(null);
  const binding = `${region.resource_type}:${region.resource_id}`;
  useEffect(() => {
    if (!enabled) return;
    let alive = true;
    apiGet<WidgetData>(widgetDataPath(scope, region.id))
      .then((next) => {
        if (alive) setSnapshot({ binding, data: next });
      })
      .catch((e) => {
        if (alive)
          setSnapshot({
            binding,
            failed: e instanceof ApiError ? e.message : "Couldn't load this widget's data.",
          });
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
}: {
  scope: CompositionScope;
  region: HomeRegion;
  title: string;
}) {
  const { snapshot } = useWidgetData(scope, region, true);
  const binding = `${region.resource_type}:${region.resource_id}`;
  if (snapshot?.failed != null && snapshot.binding === binding) {
    return (
      <p style={{ margin: 0, color: "var(--pencil)", fontSize: 13 }} data-testid="widget-offline">
        {snapshot.failed} Retry from the toolbar — nothing was saved.
      </p>
    );
  }
  if (!snapshot || snapshot.binding !== binding || !snapshot.data) {
    return (
      <p style={{ margin: 0, color: "var(--pencil)", fontSize: 13 }} data-testid="widget-loading">
        Loading&#8230;
      </p>
    );
  }
  const data = snapshot.data;
  if (data.status === "ok") {
    return (
      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
        <li style={{ fontSize: 13 }} data-testid="widget-ok">
          {title}
          <span style={{ display: "block", color: "var(--pencil)", fontSize: 12 }}>
            {region.resource_type} · {region.resource_id}
          </span>
        </li>
      </ul>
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
    <p style={{ margin: 0, color: "var(--pencil)", fontSize: 13 }} data-testid={testid}>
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
      {known && !isGitHubWidget && bound && <BoundInstanceBody scope={scope} region={region} title={title} />}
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

function PanelOverflowMenu({
  title,
  busy,
  canMoveBefore,
  canMoveAfter,
  resizeLabel,
  showRemove = true,
  onMoveBefore,
  onMoveAfter,
  onResize,
  onConfigure,
  onExpand,
  onInspect,
  onRemove,
}: {
  title: string;
  busy: boolean;
  canMoveBefore?: boolean;
  canMoveAfter?: boolean;
  resizeLabel?: string;
  showRemove?: boolean;
  onMoveBefore?: () => void;
  onMoveAfter?: () => void;
  onResize?: () => void;
  onConfigure: () => void;
  onExpand: () => void;
  onInspect: () => void;
  onRemove: () => void;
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
          {onMoveBefore && (
            <button
              type="button"
              role="menuitem"
              className="chrome-menu-item"
              disabled={busy || !canMoveBefore}
              data-action="move-up"
              onClick={() => {
                setOpen(false);
                onMoveBefore();
              }}
            >
              Move before
            </button>
          )}
          {onMoveAfter && (
            <button
              type="button"
              role="menuitem"
              className="chrome-menu-item"
              disabled={busy || !canMoveAfter}
              data-action="move-down"
              onClick={() => {
                setOpen(false);
                onMoveAfter();
              }}
            >
              Move after
            </button>
          )}
          {onResize && resizeLabel && (
            <button
              type="button"
              role="menuitem"
              className="chrome-menu-item"
              disabled={busy}
              data-action="resize"
              onClick={() => {
                setOpen(false);
                onResize();
              }}
            >
              {resizeLabel}
            </button>
          )}
          <button
            type="button"
            role="menuitem"
            className="chrome-menu-item"
            disabled={busy}
            data-action="configure"
            onClick={() => {
              setOpen(false);
              onConfigure();
            }}
          >
            Configure
          </button>
          <button
            type="button"
            role="menuitem"
            className="chrome-menu-item"
            disabled={busy}
            data-action="expand"
            onClick={() => {
              setOpen(false);
              onExpand();
            }}
          >
            Expand
          </button>
          <button
            type="button"
            role="menuitem"
            className="chrome-menu-item"
            disabled={busy}
            data-action="inspect"
            onClick={() => {
              setOpen(false);
              onInspect();
            }}
          >
            Inspect
          </button>
          {showRemove && (
            <>
              <div className="chrome-menu-sep" role="separator" />
              <button
                type="button"
                role="menuitem"
                className="chrome-menu-item chrome-menu-item-danger"
                disabled={busy}
                data-action="remove"
                onClick={() => {
                  setOpen(false);
                  onRemove();
                }}
              >
                Remove
              </button>
            </>
          )}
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
  onOpen,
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
}: {
  scope: CompositionScope;
  regions: HomeRegion[];
  sections: HomeProjectionSection[];
  busyId: string | null;
  configuringId: string | null;
  onTogglePin: (region: HomeRegion) => void;
  onConfigure: (region: HomeRegion) => void;
  onConfigureSave: (region: HomeRegion, config: Record<string, unknown>) => void;
  onConfigureCancel: () => void;
  onMove: (region: HomeRegion, position: number) => void;
  onResize: (region: HomeRegion, size: string) => void;
  onRemove: (region: HomeRegion) => void;
  onOpen: (href: string) => void;
  layoutMode?: "grid" | "worksurface";
  onResizeColumns?: (region: HomeRegion, colSpan: number) => void;
  onAddAdaptiveSlot?: (slotIndex: number) => void;
  onClearUnlockedAdaptive?: () => void;
  onDraftChange?: (dirty: boolean) => void;
  selectedInstanceId?: string | null;
  onSelectInstance?: (instanceId: string) => void;
  mobileActivePane?: "fixed" | "adaptive";
  agentDrawerOpen?: boolean;
  emptyFixedContent?: ReactNode;
}) {
  const [previewCols, setPreviewCols] = useState<Record<string, number>>({});
  const [sizeDialogRegion, setSizeDialogRegion] = useState<HomeRegion | null>(null);
  const [sizeDialogValue, setSizeDialogValue] = useState<number>(6);
  const [draggedId, setDraggedId] = useState<string | null>(null);
  const [dropTargetId, setDropTargetId] = useState<string | null>(null);
  const [activeOverlay, setActiveOverlay] = useState<{
    regionId: string;
    mode: WidgetOverlayMode;
  } | null>(null);
  const [overlaySelectedItem, setOverlaySelectedItem] = useState<string | null>(null);
  const [overlayDrafts, setOverlayDrafts] = useState<Record<string, Record<string, unknown>>>({});

  const overlayRegion = activeOverlay
    ? regions.find((r) => r.id === activeOverlay.regionId) ?? null
    : null;
  const { snapshot: overlaySnapshot } = useWidgetData(
    scope,
    overlayRegion ?? regions[0] ?? {
      id: "",
      kind: "note",
      position: 0,
      size: "1",
      pinned: false,
      resource_type: "none",
      resource_id: null,
    },
    Boolean(overlayRegion && overlayRegion.resource_type !== "none" && overlayRegion.resource_id != null),
  );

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

  const modeHost =
    overlayRegion && activeOverlay ? (
      <WidgetModeHost
        scope={scope}
        region={overlayRegion}
        title={regionTitle(overlayRegion)}
        mode={activeOverlay.mode}
        section={sectionFor(sections, overlayRegion.kind)}
        snapshot={overlaySnapshot}
        busy={busyId === overlayRegion.id}
        configuring={configuringId === overlayRegion.id}
        draft={{
          selectedItemKey: overlaySelectedItem,
          configDraft: overlayDrafts[overlayRegion.id],
        }}
        onClose={() => {
          setActiveOverlay(null);
          setOverlaySelectedItem(null);
        }}
        onSwitchMode={(nextMode) =>
          setActiveOverlay({ regionId: overlayRegion.id, mode: nextMode })
        }
        onOpen={onOpen}
        onSelectItem={setOverlaySelectedItem}
        onStartConfigure={() => onConfigure(overlayRegion)}
        onDraftChange={(values) =>
          setOverlayDrafts((prev) => ({ ...prev, [overlayRegion.id]: values }))
        }
        onConfigureSave={(config) => {
          setOverlayDrafts((prev) => {
            const copy = { ...prev };
            delete copy[overlayRegion.id];
            return copy;
          });
          onConfigureSave(overlayRegion, config);
        }}
        onConfigureCancel={onConfigureCancel}
      />
    ) : null;

  if (layoutMode !== "worksurface") {
    return (
      <>
        <div className="composition-grid" data-testid="home-regions">
          {regions.map((region, index) => {
            const title = regionTitle(region);
            const isWide = region.size === "2";
            const prev = index > 0 ? regions[index - 1] : null;
            const next = index < regions.length - 1 ? regions[index + 1] : null;
            return (
              <div
                key={region.id}
                style={isWide ? { gridColumn: "span 2" } : undefined}
                data-testid="composition-instance"
                data-instance-module={region.module ?? undefined}
                data-instance-id={region.id}
              >
                <Card className="widget-card">
                  <div className="widget-card-header">
                    <div className="widget-card-title-group">
                      <h3 className="widget-card-title">{title}</h3>
                      {region.pinned && <span className="widget-status-pill">Pinned</span>}
                    </div>
                    <div className="widget-card-controls">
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
                      <PanelOverflowMenu
                        title={title}
                        busy={busyId === region.id}
                        canMoveBefore={Boolean(prev)}
                        canMoveAfter={Boolean(next)}
                        resizeLabel={isWide ? "Shrink width" : "Widen"}
                        onMoveBefore={() => prev && onMove(region, index - 1)}
                        onMoveAfter={() => next && onMove(region, index + 1)}
                        onResize={() => onResize(region, isWide ? "1" : "2")}
                        onConfigure={() => onConfigure(region)}
                        onExpand={() => setActiveOverlay({ regionId: region.id, mode: "expanded" })}
                        onInspect={() => setActiveOverlay({ regionId: region.id, mode: "inspector" })}
                        onRemove={() => onRemove(region)}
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
                </Card>
              </div>
            );
          })}
        </div>
        {modeHost}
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
                    {region.pinned && (
                      <span className="widget-status-pill">Locked</span>
                    )}
                  </div>
                  <div className="widget-card-controls">
                    <button
                      type="button"
                      className={`widget-icon-btn${region.pinned ? " active" : ""}`}
                      disabled={busyId === region.id}
                      aria-pressed={region.pinned}
                      aria-label={region.pinned ? `Unlock ${title}` : `Lock ${title}`}
                      title={region.pinned ? "Unlock panel" : "Lock panel"}
                      data-action="pin"
                      onFocus={() => onSelectInstance?.(region.id)}
                      onClick={() => onTogglePin(region)}
                    >
                      {region.pinned ? (
                        <Lock size={14} strokeWidth={1.8} aria-hidden="true" />
                      ) : (
                        <Unlock size={14} strokeWidth={1.8} aria-hidden="true" />
                      )}
                    </button>
                    <PanelOverflowMenu
                      title={title}
                      busy={busyId === region.id}
                      canMoveBefore={canMoveBefore}
                      canMoveAfter={canMoveAfter}
                      resizeLabel={`Resize (${cols}/9 cols)`}
                      onMoveBefore={() => canMoveBefore && onMove(region, globalIdx - 1)}
                      onMoveAfter={() => canMoveAfter && onMove(region, globalIdx + 1)}
                      onResize={() => {
                        setSizeDialogRegion(region);
                        setSizeDialogValue(cols);
                      }}
                      onConfigure={() => onConfigure(region)}
                      onExpand={() => setActiveOverlay({ regionId: region.id, mode: "expanded" })}
                      onInspect={() => setActiveOverlay({ regionId: region.id, mode: "inspector" })}
                      onRemove={() => onRemove(region)}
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
          {fixedRegions.length === 0 && (
            emptyFixedContent ?? (
              <div className="worksurface-empty-fixed" data-testid="project-composition-empty">
                <p className="muted" style={{ margin: 0 }}>
                  No fixed panels in this view yet — add a widget above to begin arranging this worksurface.
                </p>
              </div>
            )
          )}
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
                    <div className="widget-card-controls">
                      <button
                        type="button"
                        className={`widget-icon-btn${slotRegion.pinned ? " active" : ""}`}
                        disabled={busyId === slotRegion.id}
                        aria-pressed={slotRegion.pinned}
                        aria-label={slotRegion.pinned ? `Unlock ${title}` : `Lock ${title}`}
                        title={slotRegion.pinned ? "Unlock adaptive slot" : "Lock adaptive slot"}
                        data-action="pin"
                        onFocus={() => onSelectInstance?.(slotRegion.id)}
                        onClick={() => onTogglePin(slotRegion)}
                      >
                        {slotRegion.pinned ? (
                          <Lock size={14} strokeWidth={1.8} aria-hidden="true" />
                        ) : (
                          <Unlock size={14} strokeWidth={1.8} aria-hidden="true" />
                        )}
                      </button>
                      <PanelOverflowMenu
                        title={title}
                        busy={busyId === slotRegion.id}
                        showRemove={!slotRegion.pinned}
                        onConfigure={() => onConfigure(slotRegion)}
                        onExpand={() => setActiveOverlay({ regionId: slotRegion.id, mode: "expanded" })}
                        onInspect={() => setActiveOverlay({ regionId: slotRegion.id, mode: "inspector" })}
                        onRemove={() => onRemove(slotRegion)}
                      />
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
      {modeHost}
    </>
  );
}
