// Contextual Expanded & Inspector widget hosts (#2555).
//
// Hosts the same canonical projection/widget-data instance in either:
// - `expanded`: focused modal dialog with full projection items, bound
//   canonical details (including GoalRunInspector for Goal views), inline
//   configuration with shared draft persistence, and optional mode persistence;
// - `inspector`: right-hand contextual drawer displaying truthful instance
//   identity, canonical binding/selected item details, provenance, config, and
//   direct canonical surface links.
//
// Keyboard & focus contract:
// - Opening moves focus into the dialog/drawer without using `autoFocus`.
// - Tab / Shift+Tab stays trapped within the active surface.
// - Escape closes the surface and restores focus to the invoking control.
// - Switching Expanded <-> Inspector preserves selection, drafts, and the
//   original invoker so focus still restores cleanly on close.

import { useEffect, useId, useRef, useState } from "react";
import {
  configFieldsFor,
  HOSTED_MODULE_REPRESENTATIONS,
  moduleForRegion,
  representationLabel,
} from "../lib/composition";
import type { HomeRegion } from "../lib/home";
import {
  buildInspectionSummary,
  isBoundRegion,
  isEscapeKey,
  itemKeyFor,
  visibleSectionItems,
} from "../lib/widgetModes";
import type {
  InspectionField,
  WidgetModeHostProps,
  WidgetOverlayMode,
  WidgetTruthfulStatus,
} from "../lib/widgetModes";
import { GoalRunInspector } from "./goals/GoalInspector";
import "../styles/widget-modes.css";

const FOCUSABLE_SELECTOR = [
  'a[href]',
  'button:not([disabled])',
  'input:not([disabled])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  '[tabindex]:not([tabindex="-1"])',
].join(", ");

function statusPillClass(status: WidgetTruthfulStatus): string {
  return `widget-mode-pill widget-mode-pill--${status}`;
}

function stateFaceClass(status: WidgetTruthfulStatus): string {
  return `widget-state-face widget-state-face--${status}`;
}

function InspectionFieldList({ fields, testId }: { fields: InspectionField[]; testId: string }) {
  if (fields.length === 0) return null;
  return (
    <dl className="widget-inspector-dl" data-testid={testId}>
      {fields.map((field) => (
        <div key={field.label} style={{ display: "contents" }}>
          <dt>{field.label}</dt>
          <dd className={field.mono ? "widget-inspector-mono" : undefined}>{field.value}</dd>
        </div>
      ))}
    </dl>
  );
}

export function WidgetConfigForm({
  instanceId,
  region,
  title,
  draftValues,
  onDraftChange,
  onSave,
  onCancel,
  idPrefix = "cfg",
}: {
  instanceId: string;
  region: HomeRegion;
  title: string;
  draftValues?: Record<string, unknown>;
  onDraftChange?: (values: Record<string, unknown>) => void;
  onSave: (config: Record<string, unknown>) => void;
  onCancel: () => void;
  idPrefix?: string;
}) {
  const moduleId = moduleForRegion(region);
  const fields = configFieldsFor(moduleId);
  const [values, setValues] = useState<Record<string, unknown>>(() => {
    const initial: Record<string, unknown> = {};
    for (const field of fields) {
      if (draftValues && draftValues[field.key] !== undefined) {
        initial[field.key] = draftValues[field.key];
      } else if (region.config?.[field.key] !== undefined) {
        initial[field.key] = region.config[field.key];
      } else {
        initial[field.key] = field.default;
      }
    }
    return initial;
  });

  const updateField = (key: string, nextValue: unknown) => {
    setValues((prev) => {
      const next = { ...prev, [key]: nextValue };
      onDraftChange?.(next);
      return next;
    });
  };

  if (fields.length === 0) {
    return (
      <p style={{ margin: "8px 0 0", fontSize: 12, color: "var(--muted)" }}>
        This widget has no configuration.
      </p>
    );
  }

  return (
    <form
      aria-label={`Configure ${title}`}
      onSubmit={(e) => {
        e.preventDefault();
        onSave(values);
      }}
      style={{ margin: "8px 0 0", display: "grid", gap: 8 }}
    >
      {fields.map((field) => {
        const inputId = `${idPrefix}-${instanceId}-${field.key}`;
        if (field.kind === "number") {
          return (
            <label key={field.key} htmlFor={inputId} style={{ fontSize: 12, display: "grid", gap: 4 }}>
              {field.label}
              <input
                id={inputId}
                type="number"
                aria-label={field.label}
                min={field.min}
                max={field.max}
                value={String(values[field.key] ?? field.default)}
                onChange={(e) => updateField(field.key, Number(e.target.value))}
              />
            </label>
          );
        }
        if (field.kind === "flag") {
          return (
            <label
              key={field.key}
              htmlFor={inputId}
              style={{ fontSize: 12, display: "flex", alignItems: "center", gap: 8 }}
            >
              <input
                id={inputId}
                type="checkbox"
                aria-label={field.label}
                checked={Boolean(values[field.key] ?? field.default)}
                onChange={(e) => updateField(field.key, e.target.checked)}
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
              rows={4}
              value={String(values[field.key] ?? "")}
              onChange={(e) => updateField(field.key, e.target.value)}
            />
          </label>
        );
      })}
      <div style={{ display: "flex", gap: 8 }}>
        <button type="submit" className="widget-mode-btn widget-mode-btn--active">
          Save
        </button>
        <button type="button" className="widget-mode-btn" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}

function useOverlayAccessibility(
  panelRef: { current: HTMLDivElement | null },
  mode: WidgetOverlayMode,
  onClose: () => void,
) {
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  // Capture invoker once on mount and restore focus on unmount.
  useEffect(() => {
    previousFocusRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    return () => {
      const previous = previousFocusRef.current;
      previousFocusRef.current = null;
      if (previous && previous.isConnected) {
        previous.focus();
      }
    };
  }, []);

  // Move focus into the panel on open and whenever switching expanded <-> inspector.
  useEffect(() => {
    panelRef.current?.focus();
  }, [panelRef, mode]);

  // Keyboard handling: Escape closes; Tab / Shift+Tab stays trapped in the panel.
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (isEscapeKey(event.key)) {
        event.preventDefault();
        onCloseRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const panel = panelRef.current;
      if (!panel) return;
      const focusables = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
        (el) => el.tabIndex !== -1 && el.offsetParent !== null,
      );
      if (focusables.length === 0) {
        event.preventDefault();
        panel.focus();
        return;
      }
      const first = focusables[0];
      const last = focusables[focusables.length - 1];
      const active = document.activeElement;
      if (event.shiftKey) {
        if (active === first || active === panel || !panel.contains(active)) {
          event.preventDefault();
          last.focus();
        }
      } else if (active === last || !panel.contains(active)) {
        event.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [panelRef]);
}

export function WidgetModeHost({
  region,
  title,
  mode,
  section,
  snapshot,
  busy,
  configuring,
  draft,
  onClose,
  onSwitchMode,
  onOpen,
  onSelectItem,
  onStartConfigure,
  onDraftChange,
  onConfigureSave,
  onConfigureCancel,
  onPersistRepresentation,
}: WidgetModeHostProps) {
  const panelRef = useRef<HTMLDivElement | null>(null);
  const titleId = useId();
  const descId = useId();
  useOverlayAccessibility(panelRef, mode, onClose);

  const summary = buildInspectionSummary(region, section, snapshot, draft);
  const bound = isBoundRegion(region);
  const moduleId = moduleForRegion(region);
  const allItems = visibleSectionItems(section?.items ?? [], region.config, mode);
  const isInspector = mode === "inspector";

  const modeTitle = (() => {
    switch (mode) {
      case "expanded":
        return `${title} — Expanded`;
      case "inspector":
        return `${title} — Inspector`;
      default: {
        const exhaustive: never = mode;
        return exhaustive;
      }
    }
  })();

  const overlayTestId = (() => {
    switch (mode) {
      case "expanded":
        return "widget-expanded-dialog";
      case "inspector":
        return "widget-inspector-drawer";
      default: {
        const exhaustive: never = mode;
        return exhaustive;
      }
    }
  })();

  return (
    <div
      className={`widget-mode-layer ${isInspector ? "widget-mode-layer--inspector" : "widget-mode-layer--expanded"}`}
      data-testid="widget-mode-layer"
    >
      <button
        type="button"
        tabIndex={-1}
        className="widget-mode-backdrop"
        aria-label={`Close ${modeTitle}`}
        onClick={onClose}
      />
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        tabIndex={-1}
        className={isInspector ? "widget-inspector-drawer" : "widget-expanded-dialog"}
        data-testid={overlayTestId}
        data-instance-id={region.id}
        data-widget-mode={mode}
      >
        <header className="widget-overlay-header">
          <div className="widget-overlay-title-group">
            <h2 id={titleId} className="widget-overlay-title">
              {title}
            </h2>
            <div id={descId} className="widget-overlay-meta">
              <span className={statusPillClass(summary.status)} data-testid="widget-mode-status">
                {summary.statusLabel}
              </span>
              <span>
                {summary.moduleId}@{summary.moduleVersion}
              </span>
              <span>Default: {representationLabel(summary.storedRepresentation)}</span>
              {summary.hasUnsavedDraft && (
                <span className="widget-mode-pill" data-testid="widget-unsaved-draft-pill">
                  Unsaved draft
                </span>
              )}
            </div>
          </div>

          <div className="widget-overlay-actions" role="group" aria-label="Widget presentation mode">
            <button
              type="button"
              className={`widget-mode-btn${mode === "expanded" ? " widget-mode-btn--active" : ""}`}
              aria-pressed={mode === "expanded"}
              onClick={() => onSwitchMode("expanded")}
              data-testid="widget-switch-expanded"
            >
              Expanded
            </button>
            <button
              type="button"
              className={`widget-mode-btn${mode === "inspector" ? " widget-mode-btn--active" : ""}`}
              aria-pressed={mode === "inspector"}
              onClick={() => onSwitchMode("inspector")}
              data-testid="widget-switch-inspector"
            >
              Inspector
            </button>
            <button
              type="button"
              className="widget-mode-btn"
              onClick={onClose}
              aria-label={`Close ${modeTitle}`}
              data-testid="widget-mode-close"
            >
              Close
            </button>
          </div>
        </header>

        <div className="widget-overlay-body">
          {region.reason && (
            <p style={{ margin: 0, fontSize: 13, color: "var(--muted)" }}>{region.reason}</p>
          )}

          {summary.status !== "ok" && (
            <div
              className={stateFaceClass(summary.status)}
              data-testid={`widget-overlay-state-${summary.status}`}
            >
              {summary.statusReason ||
                (summary.status === "loading"
                  ? "Loading canonical widget data…"
                  : summary.status === "empty"
                    ? "Nothing here yet."
                    : "This widget's data is not available.")}
            </div>
          )}

          {mode === "expanded" && (
            <>
              {bound && summary.status === "ok" && (
                <section className="widget-overlay-section" aria-label="Canonical resource details">
                  <h3 className="widget-overlay-section-title">Canonical details</h3>
                  <InspectionFieldList
                    fields={summary.detailFields}
                    testId="widget-expanded-detail-fields"
                  />
                  {summary.goalView && (
                    <GoalRunInspector
                      view={summary.goalView}
                      onOpenRun={(runId) => onOpen(`/dag-runs?run=${encodeURIComponent(runId)}`)}
                    />
                  )}
                  {summary.canonicalHref && (
                    <div>
                      <button
                        type="button"
                        className="widget-mode-btn"
                        onClick={() => onOpen(summary.canonicalHref as string)}
                      >
                        Open canonical surface
                      </button>
                    </div>
                  )}
                </section>
              )}

              {!bound && moduleId === "note" && (
                <section className="widget-overlay-section" aria-label="Note content">
                  <h3 className="widget-overlay-section-title">Note</h3>
                  {typeof region.config?.text === "string" && region.config.text.trim() ? (
                    <p className="widget-inline-note" data-testid="widget-expanded-note-text">
                      {region.config.text}
                    </p>
                  ) : (
                    <p className="widget-state-face widget-state-face--empty" style={{ margin: 0 }}>
                      Empty note — add text through Configure.
                    </p>
                  )}
                </section>
              )}

              {!bound && moduleId !== "note" && allItems.length > 0 && (
                <section className="widget-overlay-section" aria-label="Projection items">
                  <h3 className="widget-overlay-section-title">
                    Items ({allItems.length})
                  </h3>
                  <ul className="widget-item-list" data-testid="widget-expanded-items">
                    {allItems.map((item) => {
                      const key = itemKeyFor(item);
                      const selected = draft?.selectedItemKey === key;
                      return (
                        <li
                          key={key}
                          className={`widget-item-row${selected ? " widget-item-row--selected" : ""}`}
                        >
                          <button
                            type="button"
                            className="widget-item-main"
                            aria-pressed={selected}
                            onClick={() => onSelectItem(selected ? null : key)}
                          >
                            <span>{item.title}</span>
                            <span className="widget-item-meta">
                              {item.resource_type} · {item.resource_id}
                              {item.updated_at ? ` · ${item.updated_at}` : ""}
                            </span>
                          </button>
                          <button
                            type="button"
                            className="widget-mode-btn"
                            aria-label={`Inspect ${item.title}`}
                            onClick={() => {
                              onSelectItem(key);
                              onSwitchMode("inspector");
                            }}
                          >
                            Inspect
                          </button>
                          <button
                            type="button"
                            className="widget-mode-btn"
                            aria-label={`Open ${item.title}`}
                            onClick={() => onOpen(item.href)}
                          >
                            Open
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              )}

              <section className="widget-overlay-section" aria-label="Widget configuration">
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: 8,
                  }}
                >
                  <h3 className="widget-overlay-section-title">Configuration</h3>
                  {!configuring && (
                    <button
                      type="button"
                      className="widget-mode-btn"
                      disabled={busy}
                      onClick={onStartConfigure}
                    >
                      Configure
                    </button>
                  )}
                </div>
                {configuring ? (
                  <WidgetConfigForm
                    instanceId={region.id}
                    region={region}
                    title={title}
                    draftValues={draft?.configDraft}
                    onDraftChange={onDraftChange}
                    onSave={onConfigureSave}
                    onCancel={onConfigureCancel}
                    idPrefix="cfg-expanded"
                  />
                ) : summary.configEntries.length > 0 ? (
                  <InspectionFieldList
                    fields={summary.configEntries}
                    testId="widget-expanded-config-fields"
                  />
                ) : (
                  <p style={{ margin: 0, fontSize: 12, color: "var(--muted)" }}>
                    No custom configuration set.
                  </p>
                )}
              </section>
            </>
          )}

          {mode === "inspector" && (
            <>
              <section className="widget-overlay-section" aria-label="Instance identity">
                <h3 className="widget-overlay-section-title">Instance identity</h3>
                <InspectionFieldList
                  testId="widget-inspector-identity"
                  fields={[
                    { label: "Instance ID", value: region.id, mono: true },
                    {
                      label: "Module",
                      value: `${summary.moduleId}@${summary.moduleVersion}`,
                      mono: true,
                    },
                    { label: "Section kind", value: region.kind, mono: true },
                    {
                      label: "Stored mode",
                      value: representationLabel(summary.storedRepresentation),
                    },
                    { label: "Placement", value: summary.pinned ? "Pinned" : "Adaptive" },
                    { label: "Projection", value: summary.statusLabel },
                  ]}
                />
              </section>

              <section className="widget-overlay-section" aria-label="Canonical binding">
                <h3 className="widget-overlay-section-title">
                  {summary.selectedItem ? "Selected item" : "Canonical binding"}
                </h3>
                {summary.resourceType !== "none" && summary.resourceId ? (
                  <>
                    <InspectionFieldList
                      testId="widget-inspector-binding"
                      fields={[
                        { label: "Resource type", value: summary.resourceType, mono: true },
                        { label: "Resource ID", value: summary.resourceId, mono: true },
                        ...summary.detailFields,
                      ]}
                    />
                    {summary.goalView && (
                      <GoalRunInspector
                        view={summary.goalView}
                        onOpenRun={(runId) => onOpen(`/dag-runs?run=${encodeURIComponent(runId)}`)}
                      />
                    )}
                    {summary.canonicalHref && (
                      <div>
                        <button
                          type="button"
                          className="widget-mode-btn widget-mode-btn--active"
                          onClick={() => onOpen(summary.canonicalHref as string)}
                          data-testid="widget-inspector-open-canonical"
                        >
                          Open in Workspace
                        </button>
                      </div>
                    )}
                  </>
                ) : (
                  <p style={{ margin: 0, fontSize: 13, color: "var(--muted)" }}>
                    {moduleId === "note"
                      ? "This note instance references no canonical resource."
                      : "Unbound section projection. Select an item in Expanded mode to inspect its canonical reference."}
                  </p>
                )}
              </section>

              <section className="widget-overlay-section" aria-label="Stored configuration">
                <h3 className="widget-overlay-section-title">Configuration</h3>
                {summary.hasUnsavedDraft && (
                  <p style={{ margin: 0, fontSize: 12, color: "var(--warn)" }}>
                    You have unsaved configuration edits preserved in this session. Switch to
                    Expanded or Compact to finish saving.
                  </p>
                )}
                {summary.configEntries.length > 0 ? (
                  <InspectionFieldList
                    fields={summary.configEntries}
                    testId="widget-inspector-config"
                  />
                ) : (
                  <p style={{ margin: 0, fontSize: 12, color: "var(--muted)" }}>
                    No configuration fields recorded.
                  </p>
                )}
              </section>
            </>
          )}
        </div>

        <footer className="widget-overlay-footer">
          <span style={{ fontSize: 12, color: "var(--muted)" }}>
            Press Escape to return to compact view.
          </span>
          {onPersistRepresentation && (
            <div className="widget-mode-toolbar" role="group" aria-label="Save default widget mode">
              <span style={{ fontSize: 12, color: "var(--meta)" }}>Default mode:</span>
              {HOSTED_MODULE_REPRESENTATIONS.map((rep) => {
                const active = summary.storedRepresentation === rep;
                return (
                  <button
                    key={rep}
                    type="button"
                    className={`widget-mode-btn${active ? " widget-mode-btn--active" : ""}`}
                    disabled={busy || active}
                    aria-pressed={active}
                    data-testid={`widget-persist-mode-${rep}`}
                    onClick={() => onPersistRepresentation(rep)}
                  >
                    {representationLabel(rep)}
                  </button>
                );
              })}
            </div>
          )}
        </footer>
      </div>
    </div>
  );
}
