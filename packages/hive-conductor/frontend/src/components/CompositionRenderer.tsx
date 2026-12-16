// Shared composition renderer (#2554, #2555) — the one component that hosts
// widget instances for every composition host (Workspace Home, Project hosts).
// It owns the per-instance honest states and contextual presentation modes
// (compact, expanded, inspector), not any domain data:
//
// - a region names a module (stored, or the kind's default for legacy rows);
//   a module/version/representation this build does not host renders an honest
//   "not available" state, never a stand-in widget;
// - an instance bound to a canonical resource reads its data through the
//   backend's named canonical read (`widget-data`), which answers ok /
//   denied / unavailable / unsupported — the renderer displays exactly that
//   state and invents nothing;
// - an unbound instance renders its kind's section projection;
// - contextual presentation modes (#2555): compact (inline card), expanded
//   (inline full-width when stored as expanded, plus focused modal dialog),
//   and inspector (contextual slide-over drawer) preserve resource identity,
//   selection, and in-progress config drafts across transitions;
// - the controls (pin, configure, move, resize, remove, persist mode) all
//   carry the layout revision so the backend's revision contract can refuse a
//   stale editor; the page owns the handlers and the refresh.
//
// Responsive arrangement is CSS (auto-fill grid) and is deliberately
// ephemeral: the viewport reflow is never saved — only explicit control
// writes reach the durable layout.

import { useCallback, useEffect, useState } from "react";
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
import { Card, Hex } from "./shared";
import { WidgetConfigForm, WidgetModeHost } from "./WidgetModeHost";
import "../styles/widget-modes.css";

function sectionFor(sections: HomeProjectionSection[], kind: string): HomeProjectionSection | null {
  return sections.find((s) => s.kind === kind) ?? null;
}

/** One bound instance's data, fetched from the named canonical read. The
 * fetch is keyed to the binding: a re-bound instance renders its loading
 * state until the matching answer arrives, and no stale content is shown. */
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

const controlButton = {
  fontFamily: "var(--mono)",
  fontSize: 12,
  padding: "2px 6px",
} as const;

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
        {snapshot.failed} Retry from the toolbar — nothing was saved.
      </p>
    );
  }
  if (!snapshot || snapshot.binding !== binding || !snapshot.data) {
    return (
      <p style={{ margin: 0, color: "var(--muted)", fontSize: 13 }} data-testid="widget-loading">
        Loading…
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
  onPersistRepresentation,
}: CompositionRendererProps) {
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
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
          gap: 12,
        }}
        data-testid="home-regions"
      >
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
          const prev = index > 0 ? regions[index - 1] : null;
          const next = index < regions.length - 1 ? regions[index + 1] : null;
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
              <Card>
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                    marginBottom: 8,
                    flexWrap: "wrap",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "baseline", gap: 8, flexWrap: "wrap" }}>
                    <h2 style={{ margin: 0, fontSize: 16 }}>{title}</h2>
                    {region.pinned ? (
                      <Hex variant="accent">Pinned</Hex>
                    ) : (
                      <Hex variant="muted">Adaptive</Hex>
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
                  <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
                    {known && (
                      <>
                        <button
                          type="button"
                          style={controlButton}
                          aria-label={`Expand ${title}`}
                          aria-expanded={isExpandedOpen}
                          data-action="expand"
                          data-testid={`widget-expand-${region.id}`}
                          onClick={() =>
                            setOverlay((cur) => toggleOverlayMode(cur, region.id, "expanded"))
                          }
                        >
                          Expand
                        </button>
                        <button
                          type="button"
                          style={controlButton}
                          aria-label={`Inspect ${title}`}
                          aria-expanded={isInspectorOpen}
                          data-action="inspect"
                          data-testid={`widget-inspect-${region.id}`}
                          onClick={() =>
                            setOverlay((cur) => toggleOverlayMode(cur, region.id, "inspector"))
                          }
                        >
                          Inspect
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      style={controlButton}
                      disabled={busyId === region.id}
                      aria-pressed={region.pinned}
                      aria-label={region.pinned ? `Unpin ${title}` : `Pin ${title}`}
                      data-action="pin"
                      onClick={() => onTogglePin(region)}
                    >
                      {region.pinned ? "Unpin" : "Pin"}
                    </button>
                    <button
                      type="button"
                      style={controlButton}
                      disabled={busyId === region.id || !prev}
                      data-action="move-up"
                      onClick={() => prev && onMove(region, index - 1)}
                    >
                      ↑
                    </button>
                    <button
                      type="button"
                      style={controlButton}
                      disabled={busyId === region.id || !next}
                      data-action="move-down"
                      onClick={() => next && onMove(region, index + 1)}
                    >
                      ↓
                    </button>
                    <button
                      type="button"
                      style={controlButton}
                      disabled={busyId === region.id}
                      data-action="resize"
                      onClick={() => onResize(region, isWide ? "1" : "2")}
                    >
                      {isWide ? "Shrink" : "Widen"}
                    </button>
                    <button
                      type="button"
                      style={controlButton}
                      disabled={busyId === region.id}
                      data-action="configure"
                      onClick={() => onConfigure(region)}
                    >
                      Configure
                    </button>
                    <button
                      type="button"
                      style={controlButton}
                      disabled={busyId === region.id}
                      data-action="remove"
                      onClick={() => {
                        if (overlay?.instanceId === region.id) setOverlay(null);
                        onRemove(region);
                      }}
                    >
                      Remove
                    </button>
                  </div>
                </div>

                {region.reason && (
                  <p style={{ margin: "0 0 6px", fontSize: 12, color: "var(--muted)" }}>
                    {region.reason}
                  </p>
                )}

                {/* An instance whose stored identity this build does not host
                    says so instead of rendering a guess. */}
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
                    {/* A note has no section projection — its content is the
                        saved config text, so render that, not a list state. */}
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
                          style={{ margin: 0, color: "var(--muted)", fontSize: 13 }}
                          data-testid="widget-note-empty"
                        >
                          Empty note — add text through Configure.
                        </p>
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
                          <ul
                            style={{
                              listStyle: "none",
                              margin: 0,
                              padding: 0,
                              display: "grid",
                              gap: 6,
                            }}
                          >
                            {items.map((item) => {
                              const key = itemKeyFor(item);
                              return (
                                <li key={key}>
                                  <button
                                    type="button"
                                    onClick={() => {
                                      setDrafts((cur) =>
                                        updateDraftMap(cur, region.id, { selectedItemKey: key }),
                                      );
                                      onOpen(item.href);
                                    }}
                                    style={{
                                      display: "block",
                                      width: "100%",
                                      textAlign: "left",
                                      padding: "6px 8px",
                                      border: "1px solid var(--border-soft)",
                                      background: "transparent",
                                      cursor: "pointer",
                                      fontSize: 13,
                                    }}
                                  >
                                    <span>{item.title}</span>
                                    {expandedInline && (
                                      <span
                                        style={{
                                          display: "block",
                                          fontSize: 12,
                                          fontFamily: "var(--font-mono)",
                                          color: "var(--meta)",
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
