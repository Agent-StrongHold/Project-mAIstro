/** Opt-in Template Packs, Connector Library, and Add Home Space Modal.
 *
 * Domain-neutral by default:
 *   - Template Packs (`Socials`, `Artist`, `Engineering`, `PM`, `Shop`) and
 *     Connectors (`GitHub`, `Jira`, `Confluence`, `Airtable`) are OFF until
 *     explicitly installed or enabled here.
 *   - Also lets users add `Write`, `Build`, `Plan`, `Decisions`, or custom
 *     Home spaces (Home-only, never forced onto Projects per Q1).
 */

import { useEffect, useState, type FormEvent } from "react";
import { X } from "lucide-react";
import {
  ADDABLE_STARTER_SPACES,
  CONNECTOR_ADDONS,
  TEMPLATE_PACKS,
  addHomeSpace,
  installTemplatePack,
  toggleConnector,
  uninstallTemplatePack,
} from "../lib/homeSpaces";
import { BUILTIN_VIEW_TEMPLATES } from "../lib/viewTemplates";
import type { ViewTemplateId } from "../lib/viewTemplates";
import { useHomeSpaces } from "../hooks/useWorkshopLayers";

export function TemplateLibraryModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const spacesState = useHomeSpaces();
  const [customName, setCustomName] = useState("");
  const [customView, setCustomView] = useState<ViewTemplateId>("today-list");

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  function handleAddCustomSpace(e: FormEvent) {
    e.preventDefault();
    const trimmed = customName.trim();
    if (!trimmed) return;
    addHomeSpace({ name: trimmed, kind: "custom", viewTemplateId: customView });
    setCustomName("");
    onClose();
  }

  return (
    <div
      className="ws-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Template Packs and Connector Library"
      data-testid="template-library-modal"
    >
      <div className="ws-modal-panel">
        <header className="ws-customize-head">
          <div>
            <h2>Add Space · Template Packs &amp; Connectors</h2>
            <p style={{ margin: "2px 0 0", fontSize: 13, color: "var(--muted)" }}>
              All Template Packs and Connectors stay off until you opt in. Home spaces never force defaults onto Projects.
            </p>
          </div>
          <button
            type="button"
            className="ws-btn ws-btn-ghost"
            onClick={onClose}
            aria-label="Close library"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </header>

        <div className="ws-customize-body">
          {/* Quick starter & custom spaces */}
          <section className="ws-customize-section" aria-label="Add starter or custom Home space">
            <h3>Add a Home Space</h3>
            <div className="ws-meta-row">
              {ADDABLE_STARTER_SPACES.map((preset) => {
                const alreadyAdded = spacesState.spaces.some((s) => s.id === preset.id);
                return (
                  <button
                    key={preset.id}
                    type="button"
                    className="ws-btn"
                    disabled={alreadyAdded}
                    onClick={() => {
                      addHomeSpace(preset);
                      onClose();
                    }}
                  >
                    + {preset.name} {alreadyAdded ? "(Added)" : ""}
                  </button>
                );
              })}
            </div>

            <form
              onSubmit={handleAddCustomSpace}
              style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}
            >
              <input
                id="ws-custom-space-name"
                aria-label="Custom space name"
                className="ws-input"
                style={{ flex: "1 1 180px" }}
                value={customName}
                onChange={(e) => setCustomName(e.target.value)}
                placeholder="Custom space name (e.g. Research, Launch)…"
              />
              <select
                id="ws-custom-space-view"
                aria-label="Starting view template"
                className="ws-select"
                value={customView}
                onChange={(e) => setCustomView(e.target.value as ViewTemplateId)}
              >
                {BUILTIN_VIEW_TEMPLATES.map((tpl) => (
                  <option key={tpl.id} value={tpl.id}>
                    {tpl.name}
                  </option>
                ))}
              </select>
              <button
                type="submit"
                className="ws-btn ws-btn-primary"
                disabled={!customName.trim()}
              >
                Add Space
              </button>
            </form>
          </section>

          {/* Opt-in Template Packs */}
          <section className="ws-customize-section" aria-label="Opt-in Template Packs">
            <h3>Template Packs (opt-in · off by default)</h3>
            <div className="ws-library-grid">
              {TEMPLATE_PACKS.map((pack) => {
                const installed = spacesState.installedPacks.includes(pack.id);
                return (
                  <article key={pack.id} className="ws-card">
                    <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                      <strong style={{ fontSize: 16 }}>{pack.name}</strong>
                      <span className="ws-wait-age">{pack.category}</span>
                    </div>
                    <p style={{ margin: 0, fontSize: 14, color: "var(--muted)" }}>
                      {pack.description}
                    </p>
                    <span style={{ fontSize: 12, color: "var(--muted)" }}>
                      Adds: {pack.spaces.map((s) => s.name).join(" · ")}
                    </span>
                    {(pack.modules?.length ?? 0) > 0 && (
                      <span style={{ fontSize: 12, color: "var(--muted)" }}>
                        Modules: {(pack.modules ?? []).join(" · ")}
                      </span>
                    )}
                    {(pack.coreWidgets?.length ?? 0) > 0 && (
                      <span style={{ fontSize: 12, color: "var(--muted)" }}>
                        Core widgets: {(pack.coreWidgets ?? []).join(" · ")} (zero engineering module deps)
                      </span>
                    )}
                    {(pack.agents?.length ?? 0) > 0 && (
                      <span style={{ fontSize: 12, color: "var(--muted)" }}>
                        Agents: {(pack.agents ?? []).join(", ")}
                      </span>
                    )}
                    {pack.recommendedLookId && (
                      <span style={{ fontSize: 12, color: "var(--muted)" }}>
                        Colour Look hook: {pack.recommendedLookId}
                      </span>
                    )}
                    <div className="ws-actions-row">
                      {installed ? (
                        <button
                          type="button"
                          className="ws-btn ws-btn-danger"
                          onClick={() => uninstallTemplatePack(pack.id)}
                        >
                          Remove Pack
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="ws-btn ws-btn-primary"
                          onClick={() => installTemplatePack(pack.id)}
                        >
                          Install Pack
                        </button>
                      )}
                    </div>
                  </article>
                );
              })}
            </div>
          </section>

          {/* Opt-in Connector Addons */}
          <section className="ws-customize-section" aria-label="Opt-in Connectors">
            <h3>Connectors (opt-in · off by default)</h3>
            <div className="ws-library-grid">
              {CONNECTOR_ADDONS.map((conn) => {
                const enabled = spacesState.enabledConnectors.includes(conn.id);
                return (
                  <article key={conn.id} className="ws-card">
                    <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                      <strong style={{ fontSize: 16 }}>{conn.name}</strong>
                      <span className="ws-wait-age">{enabled ? "Enabled" : "Off"}</span>
                    </div>
                    <p style={{ margin: 0, fontSize: 14, color: "var(--muted)" }}>
                      {conn.description}
                    </p>
                    <span style={{ fontSize: 12, color: "var(--muted)" }}>{conn.scopeNote}</span>
                    <div className="ws-actions-row">
                      <button
                        type="button"
                        className={`ws-btn${enabled ? "" : " ws-btn-primary"}`}
                        aria-pressed={enabled}
                        onClick={() => toggleConnector(conn.id)}
                      >
                        {enabled ? "Disable" : "Enable Connector"}
                      </button>
                    </div>
                  </article>
                );
              })}
            </div>
          </section>
        </div>

        <footer className="ws-customize-foot">
          <span style={{ fontSize: 13, color: "var(--muted)" }}>
            Installed packs: {spacesState.installedPacks.length} · Enabled connectors:{" "}
            {spacesState.enabledConnectors.length}
          </span>
          <button type="button" className="ws-btn" onClick={onClose}>
            Done
          </button>
        </footer>
      </div>
    </div>
  );
}
