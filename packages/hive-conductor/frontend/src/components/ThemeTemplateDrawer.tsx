/** Unified 4-Layer Customize Drawer (`ThemeTemplateDrawer.tsx`).
 *
 * Exposes all four independent presentation layers in one calm, scannable panel:
 *   1. Look (colour-only — ADR-091626-ba4f §3; includes custom JSON registration)
 *   2. Frame (per device — Chrome Tabs / Calm Sidebar / Bottom Tabs)
 *   3. View Template (for the active Home space + Tabs | Canvas Overview)
 *   4. Assist (per person — enlarged reading scale, plain words, walkthrough tips,
 *      confirm before changes)
 * Plus Reset to defaults and Add from Template Pack Library.
 */

import { useEffect, useState, type FormEvent } from "react";
import { X } from "lucide-react";
import {
  registerLookPack,
  removeCustomLookPack,
  resetLook,
  setLook,
} from "../lib/looks";
import { BUILTIN_FRAMES, resetFrame, setFrame } from "../lib/frames";
import { resetAssist, setAssistPreferences, toggleAssist } from "../lib/assist";
import {
  resetHomeSpaces,
  setHomeSpaceView,
  setOverviewMode,
} from "../lib/homeSpaces";
import type { ViewTemplateId } from "../lib/viewTemplates";
import { getSelectableTemplatesForSpaceKind } from "../lib/viewTemplates";
import {
  useAssist,
  useFrame,
  useHomeSpaces,
  useLook,
} from "../hooks/useWorkshopLayers";

const SAMPLE_CUSTOM_LOOK = JSON.stringify(
  {
    id: "forest-ink",
    name: "Forest Ink",
    description: "Custom colour-only look pack.",
    scheme: "light",
    tokens: {
      "--bg": "#f1f4ef",
      "--surface": "#fafcf9",
      "--bloom": "linear-gradient(180deg, #f4f7f2 0%, #f1f4ef 100%)",
      "--accent": "#1f5e3b",
      "--accent-on": "#ffffff",
    },
  },
  null,
  2,
);

export function ThemeTemplateDrawer({
  open,
  onClose,
  onOpenLibrary,
  layers,
}: {
  open: boolean;
  onClose: () => void;
  onOpenLibrary: () => void;
  /** Which of the optional layers the shell hosting this panel can actually
   * show. A layer it cannot show is left out rather than offered as a control
   * that changes nothing. Look and Assist work in any shell. */
  layers?: { frame?: boolean; view?: boolean };
}) {
  const showFrame = layers?.frame ?? true;
  const showView = layers?.view ?? true;
  const layerNames = ["Look", showFrame && "Frame", showView && "View", "Assist"].filter(Boolean);
  const lookState = useLook();
  const frameId = useFrame();
  const assist = useAssist();
  const spacesState = useHomeSpaces();

  const [showCustomForm, setShowCustomForm] = useState(false);
  const [customJson, setCustomJson] = useState(SAMPLE_CUSTOM_LOOK);
  const [customError, setCustomError] = useState<string | null>(null);
  const [customSuccess, setCustomSuccess] = useState<string | null>(null);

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

  const activeSpace =
    spacesState.spaces.find((s) => s.id === spacesState.activeSpaceId) ??
    spacesState.spaces[0] ??
    null;
  const selectableViews = activeSpace
    ? getSelectableTemplatesForSpaceKind(activeSpace.kind)
    : [];

  function handleRegisterCustom(e: FormEvent) {
    e.preventDefault();
    setCustomError(null);
    setCustomSuccess(null);
    try {
      const parsed = JSON.parse(customJson) as unknown;
      const result = registerLookPack(parsed);
      if (!result.ok) {
        setCustomError(result.errors.join(" "));
        return;
      }
      setLook(result.pack.id);
      setCustomSuccess(`Registered and applied "${result.pack.name}".`);
    } catch {
      setCustomError("Invalid JSON. Paste a colour-only LookPack descriptor.");
    }
  }

  function handleResetAll() {
    resetLook();
    resetFrame();
    resetAssist();
    resetHomeSpaces();
    setCustomError(null);
    setCustomSuccess("Back to the Workspace theme and the default settings.");
  }

  return (
    <div
      className="ws-drawer-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="Customize Workshop"
      data-testid="customize-drawer"
    >
      <button
        type="button"
        aria-label="Close customize panel"
        onClick={onClose}
        style={{
          flex: "1 1 auto",
          border: 0,
          background: "transparent",
          cursor: "default",
          minHeight: 0,
          padding: 0,
        }}
      />
      <aside className="ws-customize-drawer">
        <header className="ws-customize-head">
          <div>
            <h2>Customize Workshop</h2>
            <p style={{ margin: "2px 0 0", fontSize: 13, color: "var(--muted)" }}>
              {layerNames.length} independent layers: {layerNames.join(" · ")}
            </p>
          </div>
          <button
            type="button"
            className="ws-btn ws-btn-ghost"
            onClick={onClose}
            aria-label="Close customize drawer"
          >
            <X size={18} aria-hidden="true" />
          </button>
        </header>

        <div className="ws-customize-body">
          {/* Layer 1 — Look (colour only) */}
          <section className="ws-customize-section" aria-label="Look colour packs">
            <h3>Look (colour only)</h3>
            <p style={{ margin: 0, fontSize: 13, color: "var(--muted)" }}>
              Sets only the 5 colour tokens (<code>--bg</code>, <code>--surface</code>,{" "}
              <code>--bloom</code>, <code>--accent</code>, <code>--accent-on</code>). Body text
              stays ≥16px and touch targets ≥44px.
            </p>
            <div className="ws-look-grid" role="group" aria-label="Choose colour look">
              <button
                type="button"
                className="ws-look-card"
                aria-pressed={lookState.activeId === null}
                data-testid="look-option-workspace-theme"
                onClick={() => resetLook()}
              >
                <div className="ws-look-swatches" aria-hidden="true">
                  <span className="ws-look-swatch ws-look-swatch-none" />
                  <span className="ws-look-swatch ws-look-swatch-none" />
                  <span className="ws-look-swatch ws-look-swatch-none" />
                </div>
                <strong style={{ fontSize: 14 }}>Workspace theme</strong>
                <span style={{ fontSize: 12, color: "var(--muted)" }}>
                  No Look · each Workspace keeps its own colours, in light or dark
                </span>
              </button>
              {lookState.packs.map((pack) => {
                const selected = pack.id === lookState.activeId;
                return (
                  <button
                    key={pack.id}
                    type="button"
                    className="ws-look-card"
                    aria-pressed={selected}
                    data-testid={`look-option-${pack.id}`}
                    onClick={() => setLook(pack.id)}
                  >
                    <div className="ws-look-swatches" aria-hidden="true">
                      <span className="ws-look-swatch" style={{ background: pack.tokens["--bg"] }} />
                      <span className="ws-look-swatch" style={{ background: pack.tokens["--surface"] }} />
                      <span className="ws-look-swatch" style={{ background: pack.tokens["--accent"] }} />
                    </div>
                    <strong style={{ fontSize: 14 }}>{pack.name}</strong>
                    <span style={{ fontSize: 12, color: "var(--muted)" }}>
                      {pack.scheme === "dark" ? "Dark" : "Light"} · {pack.description}
                    </span>
                  </button>
                );
              })}
            </div>

            {lookState.packs.some((p) => !p.builtin) && (
              <div className="ws-meta-row">
                {lookState.packs
                  .filter((p) => !p.builtin)
                  .map((p) => (
                    <button
                      key={p.id}
                      type="button"
                      className="ws-btn ws-btn-ghost"
                      onClick={() => removeCustomLookPack(p.id)}
                    >
                      Remove {p.name}
                    </button>
                  ))}
              </div>
            )}

            <div>
              <button
                type="button"
                className="ws-btn"
                onClick={() => setShowCustomForm((v) => !v)}
                aria-expanded={showCustomForm}
              >
                {showCustomForm ? "Hide custom Look JSON" : "Register custom colour-only Look"}
              </button>
            </div>

            {showCustomForm && (
              <form onSubmit={handleRegisterCustom} style={{ display: "flex", flexDirection: "column", gap: 8 }}>
                <label htmlFor="ws-custom-look-json" style={{ fontSize: 13, fontWeight: 600, display: "flex", flexDirection: "column", gap: 6 }}>
                  <span>LookPack JSON (font/density tokens rejected by schema)</span>
                  <textarea
                    id="ws-custom-look-json"
                    aria-label="LookPack JSON descriptor"
                    className="ws-input"
                    rows={8}
                    style={{ fontFamily: "var(--font-mono)", fontSize: 12, resize: "vertical" }}
                    value={customJson}
                    onChange={(e) => setCustomJson(e.target.value)}
                  />
                </label>
                {customError && (
                  <p role="alert" style={{ margin: 0, fontSize: 13, color: "var(--danger)" }}>
                    {customError}
                  </p>
                )}
                {customSuccess && (
                  <p role="status" style={{ margin: 0, fontSize: 13, color: "var(--success)" }}>
                    {customSuccess}
                  </p>
                )}
                <button type="submit" className="ws-btn ws-btn-primary">
                  Validate &amp; Apply Look
                </button>
              </form>
            )}
          </section>

          {/* Layer 2 — Frame (per device) */}
          {showFrame && (
          <section className="ws-customize-section" aria-label="Shell frame layout">
            <h3>Frame (per device)</h3>
            <div className="ws-segmented" role="group" aria-label="Select shell frame" style={{ width: "100%" }}>
              {BUILTIN_FRAMES.map((frame) => (
                <button
                  key={frame.id}
                  type="button"
                  style={{ flex: 1 }}
                  aria-pressed={frameId === frame.id}
                  data-testid={`frame-option-${frame.id}`}
                  onClick={() => setFrame(frame.id)}
                >
                  {frame.shortName}
                </button>
              ))}
            </div>
            <p style={{ margin: 0, fontSize: 13, color: "var(--muted)" }}>
              {BUILTIN_FRAMES.find((f) => f.id === frameId)?.description}
            </p>
          </section>

          )}

          {/* Layer 3 — View Template (per space) */}
          {showView && (
          <section className="ws-customize-section" aria-label="Active space view template">
            <h3>View Template {activeSpace ? `(${activeSpace.name} space)` : ""}</h3>
            {activeSpace ? (
              <>
                <select
                  id="ws-drawer-view-select"
                  aria-label={`View template for ${activeSpace.name}`}
                  className="ws-select"
                  value={activeSpace.viewTemplateId}
                  onChange={(e) =>
                    setHomeSpaceView(activeSpace.id, e.target.value as ViewTemplateId)
                  }
                >
                  {selectableViews.map((tpl) => (
                    <option key={tpl.id} value={tpl.id}>
                      {tpl.name} — {tpl.bestFor}
                    </option>
                  ))}
                </select>
                <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                  <span style={{ fontSize: 13, color: "var(--muted)" }}>Space overview</span>
                  <div className="ws-segmented" role="group" aria-label="Overview mode">
                    <button
                      type="button"
                      aria-pressed={spacesState.overviewMode === "tabs"}
                      onClick={() => setOverviewMode("tabs")}
                    >
                      Tabs
                    </button>
                    <button
                      type="button"
                      aria-pressed={spacesState.overviewMode === "canvas"}
                      onClick={() => setOverviewMode("canvas")}
                    >
                      Canvas
                    </button>
                  </div>
                </div>
              </>
            ) : (
              <p style={{ margin: 0, fontSize: 13, color: "var(--muted)" }}>
                Add a Home space to pick its View template.
              </p>
            )}
          </section>

          )}

          {/* Layer 4 — Assist overlay */}
          <section className="ws-customize-section" aria-label="Assist accessibility overlay">
            <h3>Assist (works with any Look)</h3>
            <label
              htmlFor="ws-assist-enabled"
              style={{
                display: "flex",
                alignItems: "center",
                gap: 10,
                padding: "10px 12px",
                border: "1px solid var(--ws-border-strong)",
                borderRadius: 9,
                cursor: "pointer",
                fontWeight: 700,
              }}
            >
              <input
                id="ws-assist-enabled"
                type="checkbox"
                aria-label="Enable Assist mode"
                checked={assist.enabled}
                data-testid="assist-master-toggle"
                onChange={(e) => toggleAssist(e.target.checked)}
                style={{ width: 20, height: 20, minHeight: 20 }}
              />
              Enable Assist mode (larger reading scale &amp; spacing)
            </label>

            <div style={{ display: "flex", flexDirection: "column", gap: 8, paddingLeft: 6 }}>
              <label
                htmlFor="ws-assist-plain"
                style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 14, cursor: "pointer" }}
              >
                <input
                  id="ws-assist-plain"
                  type="checkbox"
                  aria-label="Plain-language labels"
                  checked={assist.plainLanguage}
                  disabled={!assist.enabled}
                  onChange={(e) => setAssistPreferences({ plainLanguage: e.target.checked })}
                  style={{ width: 18, height: 18, minHeight: 18 }}
                />
                Plain-language labels
              </label>
              <label
                htmlFor="ws-assist-tips"
                style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 14, cursor: "pointer" }}
              >
                <input
                  id="ws-assist-tips"
                  type="checkbox"
                  aria-label="Guided walkthrough tips"
                  checked={assist.showWalkthroughTips}
                  disabled={!assist.enabled}
                  onChange={(e) => setAssistPreferences({ showWalkthroughTips: e.target.checked })}
                  style={{ width: 18, height: 18, minHeight: 18 }}
                />
                Guided walkthrough tips
              </label>
              <label
                htmlFor="ws-assist-confirm"
                style={{ display: "flex", alignItems: "center", gap: 10, fontSize: 14, cursor: "pointer" }}
              >
                <input
                  id="ws-assist-confirm"
                  type="checkbox"
                  aria-label="Confirm before changes"
                  checked={assist.confirmEveryStep}
                  disabled={!assist.enabled}
                  onChange={(e) => setAssistPreferences({ confirmEveryStep: e.target.checked })}
                  style={{ width: 18, height: 18, minHeight: 18 }}
                />
                Confirm before changes
              </label>
            </div>
          </section>
        </div>

        <footer className="ws-customize-foot">
          <button
            type="button"
            className="ws-btn ws-btn-primary"
            onClick={() => {
              onClose();
              onOpenLibrary();
            }}
          >
            Add from Template Pack Library
          </button>
          <button
            type="button"
            className="ws-btn"
            data-testid="customize-reset-defaults"
            onClick={handleResetAll}
          >
            Reset to defaults
          </button>
        </footer>
      </aside>
    </div>
  );
}
