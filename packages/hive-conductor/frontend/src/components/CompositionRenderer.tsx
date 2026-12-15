// Shared composition renderer (#2554) — hosts widget instances across
// Workspace Home and Project hosts with calm, quiet card chrome:
// title + subtle pin toggle + single `⋯` overflow menu for layout actions.

import { useEffect, useRef, useState } from "react";
import { MoreHorizontal, Pin } from "lucide-react";
import { ApiError, apiGet } from "../lib/api";
import type { HomeProjectionSection, HomeRegion } from "../lib/home";
import type { CompositionScope, WidgetData } from "../lib/composition";
import {
  checkHostedInstance,
  configFieldsFor,
  moduleForRegion,
  regionTitle,
  widgetDataPath,
} from "../lib/composition";
import { Card } from "./shared";

function sectionFor(sections: HomeProjectionSection[], kind: string): HomeProjectionSection | null {
  return sections.find((s) => s.kind === kind) ?? null;
}

function useWidgetData(
  scope: CompositionScope,
  region: HomeRegion,
  enabled: boolean,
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
  }, [scope.host, scope.workspaceId, scope.projectId, region.id, binding, enabled]);
  return { snapshot };
}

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
      <p style={{ margin: "8px 0 0", fontSize: 13, color: "var(--muted)" }}>
        This widget has no configuration.
      </p>
    );
  }
  return (
    <form
      aria-label={`Configure ${regionTitle(region)}`}
      className="widget-config-form"
      onSubmit={(e) => {
        e.preventDefault();
        onSave(values);
      }}
    >
      {fields.map((field) => {
        const inputId = `cfg-${instanceId}-${field.key}`;
        if (field.kind === "number") {
          return (
            <label key={field.key} htmlFor={inputId} className="widget-config-field">
              <span>{field.label}</span>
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
            <label key={field.key} htmlFor={inputId} className="widget-config-flag">
              <input
                id={inputId}
                type="checkbox"
                aria-label={field.label}
                checked={Boolean(values[field.key] ?? field.default)}
                onChange={(e) =>
                  setValues((prev) => ({ ...prev, [field.key]: e.target.checked }))
                }
              />
              <span>{field.label}</span>
            </label>
          );
        }
        return (
          <label key={field.key} htmlFor={inputId} className="widget-config-field">
            <span>{field.label}</span>
            <textarea
              id={inputId}
              rows={3}
              aria-label={field.label}
              maxLength={field.max_length}
              value={String(values[field.key] ?? "")}
              onChange={(e) => setValues((prev) => ({ ...prev, [field.key]: e.target.value }))}
            />
          </label>
        );
      })}
      <div className="widget-config-actions">
        <button type="submit" className="widget-btn-primary">
          Save
        </button>
        <button type="button" className="widget-btn-secondary" onClick={onCancel}>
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
      <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 6 }}>
        <li style={{ fontSize: 13 }} data-testid="widget-ok">
          {title}
          <span style={{ display: "block", color: "var(--muted)", fontSize: 12 }}>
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
  onDismiss?: (region: HomeRegion) => void;
  onOpen: (href: string) => void;
}) {
  return (
    <div className="composition-grid" data-testid="home-regions">
      {regions.map((region, index) => {
        const hosted = checkHostedInstance(region);
        const known = hosted.hosted;
        const title = regionTitle(region);
        const section = sectionFor(sections, region.kind);
        const status = section?.status ?? "empty";
        const items = section?.items ?? [];
        const isWide = region.size === "2";
        const hasPrev = index > 0;
        const hasNext = index < regions.length - 1;
        const bound = region.resource_type !== "none" && region.resource_id != null;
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
                  {region.pinned && (
                    <span className="widget-status-pill">Pinned</span>
                  )}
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
                    onRemove={onRemove}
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
                      onClick={() => (onDismiss ? onDismiss(region) : onRemove(region))}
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
                <p style={{ margin: 0, color: "var(--muted)", fontSize: 13 }} data-testid="widget-unknown-module">
                  This widget is not available in this build: {hosted.reason}.
                </p>
              )}

              {known && bound && (
                <BoundInstanceBody scope={scope} region={region} title={title} />
              )}

              {known && !bound && configuringId === region.id && (
                <ConfigForm
                  instanceId={region.id}
                  region={region}
                  onSave={(config) => onConfigureSave(region, config)}
                  onCancel={onConfigureCancel}
                />
              )}

              {known && !bound && configuringId !== region.id && (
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
                          {items.map((item) => (
                            <li key={`${item.resource_type}:${item.resource_id}`}>
                              <button
                                type="button"
                                className="widget-item-row"
                                onClick={() => onOpen(item.href)}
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

              {configuringId === region.id && bound && (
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
