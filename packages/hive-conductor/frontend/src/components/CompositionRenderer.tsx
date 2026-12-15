// Shared composition renderer (#2554) — the one component that hosts widget
// instances for every composition host (Workspace Home now, Project hosts as
// they land). It owns the per-instance honest states, not any domain data:
//
// - a region names a module (stored, or the kind's default for legacy rows);
//   a module this build does not host renders an honest "not available"
//   state, never a stand-in widget;
// - an instance bound to a canonical resource reads its data through the
//   backend's named canonical read (`widget-data`), which answers ok /
//   denied / unavailable / unsupported — the renderer displays exactly that
//   state and invents nothing;
// - an unbound instance renders its kind's section projection;
// - the controls (pin, configure, move, resize, remove) all carry the
//   layout revision so the backend's revision contract can refuse a stale
//   editor; the page owns the handlers and the refresh.
//
// Responsive arrangement is CSS (auto-fill grid) and is deliberately
// ephemeral: the viewport reflow is never saved — only explicit control
// writes reach the durable layout.

import { useEffect, useState } from "react";
import { ApiError, apiGet } from "../lib/api";
import type { HomeProjectionSection, HomeRegion } from "../lib/home";
import type { CompositionScope, WidgetData } from "../lib/composition";
import { checkHostedInstance, configFieldsFor, moduleForRegion, regionTitle, widgetDataPath } from "../lib/composition";
import { isGitHubWorksurfaceModule } from "../lib/githubWorksurface";
import { GitHubWorksurfaceWidget } from "./GitHubWorksurfaceWidget";
import { Card, Hex } from "./shared";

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
          setSnapshot({ binding, failed: e instanceof ApiError ? e.message : "Couldn't load this widget's data." });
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

function ConfigForm({
  instanceId,
  region,
  onSave,
  onCancel,
}: {
  instanceId: string;
  region: HomeRegion;
  onSave: (config: Record<string, unknown>) => void;
  onCancel: () => void;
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
        onSave(values);
      }}
      style={{ margin: "8px 0 0", display: "grid", gap: 6 }}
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
                onChange={(e) =>
                  setValues((prev) => ({ ...prev, [field.key]: Number(e.target.value) }))
                }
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
                onChange={(e) =>
                  setValues((prev) => ({ ...prev, [field.key]: e.target.checked }))
                }
              />
              {field.label}
            </label>
          );
        }
        return (
          <label key={field.key} htmlFor={inputId} style={{ fontSize: 12, display: "grid", gap: 2 }}>
            {field.label}
            <textarea
              id={inputId}
              aria-label={field.label}
              maxLength={field.max_length}
              value={String(values[field.key] ?? "")}
              onChange={(e) => setValues((prev) => ({ ...prev, [field.key]: e.target.value }))}
            />
          </label>
        );
      })}
      <div style={{ display: "flex", gap: 6 }}>
        <button type="submit" style={controlButton}>
          Save
        </button>
        <button type="button" style={controlButton} onClick={onCancel}>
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
        Loading…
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
}) {
  return (
    <div
      style={{
        display: "grid",
        gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
        gap: 12,
      }}
      data-testid="home-regions"
    >
      {regions.map((region, index) => {
        // A module this build does not host renders an honest unavailable
        // state below; the title falls back to the raw module id.
        // The full stored identity (module, version, representation) must
        // resolve against this build's hosted table before the normal
        // rendering branch; a mismatch renders the honest unavailable state
        // below. Legacy rows without module identity keep the fallback.
        const hosted = checkHostedInstance(region);
        const known = hosted.hosted;
        const resolvedModule = moduleForRegion(region);
        const isGitHubWidget = isGitHubWorksurfaceModule(resolvedModule);
        const title = regionTitle(region);
        const section = sectionFor(sections, region.kind);
        const status = section?.status ?? "empty";
        const items = section?.items ?? [];
        const isWide = region.size === "2";
        const prev = index > 0 ? regions[index - 1] : null;
        const next = index < regions.length - 1 ? regions[index + 1] : null;
        const bound = region.resource_type !== "none" && region.resource_id != null;
        return (
          <div
            key={region.id}
            style={isWide ? { gridColumn: "span 2" } : undefined}
            data-testid="composition-instance"
            data-instance-module={region.module ?? undefined}
            data-instance-id={region.id}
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
                </div>
                <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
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
                    onClick={() => onRemove(region)}
                  >
                    Remove
                  </button>
                </div>
              </div>

              {region.reason && (
                <p style={{ margin: "0 0 6px", fontSize: 12, color: "var(--pencil)" }}>
                  {region.reason}
                </p>
              )}

              {/* An instance whose stored identity this build does not host
                  says so instead of rendering a guess. */}
              {!known && (
                <p style={{ margin: 0, color: "var(--pencil)", fontSize: 13 }} data-testid="widget-unknown-module">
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
                <BoundInstanceBody scope={scope} region={region} title={title} />
              )}

              {known && (!bound || isGitHubWidget) && configuringId === region.id && (
                <ConfigForm
                  instanceId={region.id}
                  region={region}
                  onSave={(config) => onConfigureSave(region, config)}
                  onCancel={onConfigureCancel}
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
                />
              )}
            </Card>
          </div>
        );
      })}
    </div>
  );
}
