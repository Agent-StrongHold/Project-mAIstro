// Project composition host (#2554/#2862) — quiet, Chrome-new-tab-inspired
// worksurface with user-editable, user-deletable starter templates
// (`Know`, `Do`, `Write`, `Make`, `Build`) and an opt-in Addon Library link.

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Blocks, FileText, Plus, Sparkles } from "lucide-react";
import { ApiError, apiDelete, apiGet, apiPost } from "../lib/api";
import { openAddonLibrary } from "../lib/addonLibrary";
import type { HomeLayout, HomeRegion } from "../lib/home";
import type { CompositionScope } from "../lib/composition";
import {
  ADDABLE_MODULES,
  addRegionPath,
  compositionPath,
  moduleForRegion,
  projectPreferencesPath,
  regionControlPath,
  removeRegionPath,
} from "../lib/composition";
import { STARTER_TAB_TEMPLATES, type StarterTabTemplate } from "../lib/starterTemplates";
import { Card, useToast } from "./shared";
import { CompositionRenderer } from "./CompositionRenderer";

function projectScope(workspaceId: string, projectId: string): CompositionScope {
  return { host: "project", workspaceId, projectId };
}

function applyRegionUpdate(prev: HomeLayout, result: HomeLayout & { ok?: boolean }): HomeLayout {
  void prev;
  return { revision: result.revision, updatedAt: result.updatedAt, regions: result.regions };
}

export function ProjectComposition({
  workspaceId,
  projectId,
}: {
  workspaceId: string;
  projectId: string;
}) {
  const toast = useToast();
  const navigate = useNavigate();
  const [layout, setLayout] = useState<HomeLayout | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const [addMenuOpen, setAddMenuOpen] = useState(false);
  const [templateMenuOpen, setTemplateMenuOpen] = useState(false);
  const addMenuRef = useRef<HTMLDivElement>(null);
  const templateMenuRef = useRef<HTMLDivElement>(null);

  const scope = useMemo(() => projectScope(workspaceId, projectId), [workspaceId, projectId]);

  useEffect(() => {
    if (!addMenuOpen && !templateMenuOpen) return;
    const onDocClick = (event: MouseEvent) => {
      if (addMenuRef.current && !addMenuRef.current.contains(event.target as Node)) {
        setAddMenuOpen(false);
      }
      if (templateMenuRef.current && !templateMenuRef.current.contains(event.target as Node)) {
        setTemplateMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setAddMenuOpen(false);
        setTemplateMenuOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [addMenuOpen, templateMenuOpen]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const next = await apiGet<HomeLayout>(compositionPath(scope));
      setLayout({ revision: next.revision, updatedAt: next.updatedAt, regions: next.regions });
      setError(null);
    } catch (e) {
      const message = e instanceof ApiError ? e.message : "Couldn't load this project's composition.";
      setError(message);
    } finally {
      setLoading(false);
    }
  }, [scope]);

  useEffect(() => {
    const first = setTimeout(() => void load(), 0);
    return () => clearTimeout(first);
  }, [load]);

  const regions = useMemo(() => {
    const list = layout?.regions ?? [];
    return [...list].sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
  }, [layout]);

  const control = useCallback(
    async (label: string, regionId: string, send: () => Promise<HomeLayout & { ok?: boolean }>) => {
      if (layout == null) return;
      setBusyId(regionId);
      try {
        const result = await send();
        setLayout(applyRegionUpdate(layout, result));
      } catch (e) {
        toast(e instanceof ApiError ? e.message : `Couldn't ${label}.`, "error");
        await load();
      } finally {
        setBusyId(null);
      }
    },
    [layout, toast, load],
  );

  const onTogglePin = (region: HomeRegion) => {
    if (layout == null) return;
    setBusyId(region.id);
    apiPost<{ ok: boolean; revision: number; region: HomeRegion | null }>(
      regionControlPath(scope, region.id, "pin"),
      { pinned: !region.pinned, expectedRevision: layout.revision },
    )
      .then((result) => {
        setLayout((prev) => {
          if (!prev) return prev;
          const nextRegions = prev.regions.map((r) =>
            r.id === region.id && result.region
              ? { ...r, ...result.region }
              : r.id === region.id
                ? { ...r, pinned: !region.pinned }
                : r,
          );
          return { ...prev, revision: result.revision, regions: nextRegions };
        });
      })
      .catch(async (e) => {
        toast(e instanceof ApiError ? e.message : "Couldn't update pin.", "error");
        await load();
      })
      .finally(() => setBusyId(null));
  };

  const onAddModule = (moduleId: string) => {
    if (layout == null) return;
    setAddMenuOpen(false);
    void control("add the widget", "new", () =>
      apiPost<HomeLayout & { ok: boolean }>(addRegionPath(scope), {
        module: moduleId,
        expectedRevision: layout.revision,
      }),
    );
  };

  const applyStarterTemplate = async (template: StarterTabTemplate) => {
    if (layout == null || busyId !== null) return;
    setTemplateMenuOpen(false);
    setBusyId(`template:${template.id}`);
    try {
      let current = layout;
      for (const moduleId of template.modules) {
        const next = await apiPost<HomeLayout & { ok: boolean }>(addRegionPath(scope), {
          module: moduleId,
          expectedRevision: current.revision,
        });
        current = applyRegionUpdate(current, next);
      }
      setLayout(current);
      toast(`Applied "${template.title}" starter layout`, "ok");
    } catch (e) {
      toast(e instanceof ApiError ? e.message : `Couldn't apply "${template.title}" template.`, "error");
      await load();
    } finally {
      setBusyId(null);
    }
  };

  const onOpen = (href: string) => {
    if (href.startsWith("/")) navigate(href);
    else window.location.assign(href);
  };

  return (
    <section
      aria-label="Project composition"
      className="project-composition"
      data-testid="project-composition"
    >
      <div className="project-composition-toolbar">
        <div className="project-toolbar-group">
          <div className="project-popover-wrap" ref={templateMenuRef}>
            <button
              type="button"
              className="project-subtle-btn"
              aria-haspopup="menu"
              aria-expanded={templateMenuOpen}
              disabled={busyId !== null || layout == null}
              data-testid="starter-templates-trigger"
              onClick={() => {
                setAddMenuOpen(false);
                setTemplateMenuOpen((v) => !v);
              }}
            >
              <Sparkles size={14} strokeWidth={1.7} aria-hidden="true" />
              <span>Starter templates</span>
            </button>
            {templateMenuOpen && (
              <div className="starter-template-menu" role="menu" aria-label="Starter activity templates">
                <div className="starter-template-menu-note">
                  Optional, editable, deletable starter layouts
                </div>
                {STARTER_TAB_TEMPLATES.map((tpl) => (
                  <button
                    key={tpl.id}
                    type="button"
                    role="menuitem"
                    className="starter-template-item"
                    onClick={() => void applyStarterTemplate(tpl)}
                  >
                    <span className="starter-template-name">{tpl.title}</span>
                    <span className="starter-template-desc">{tpl.tagline}</span>
                  </button>
                ))}
              </div>
            )}
          </div>

          <div className="project-popover-wrap" ref={addMenuRef}>
            <button
              type="button"
              className="project-primary-btn"
              aria-haspopup="menu"
              aria-expanded={addMenuOpen}
              disabled={busyId !== null || layout == null}
              data-testid="project-add-widget"
              onClick={() => {
                setTemplateMenuOpen(false);
                setAddMenuOpen((v) => !v);
              }}
            >
              <Plus size={14} strokeWidth={2} aria-hidden="true" />
              <span>Add widget</span>
            </button>
            {addMenuOpen && (
              <div className="home-add-widget-menu" role="menu" aria-label="Add widget">
                {ADDABLE_MODULES.map((m) => (
                  <button
                    key={m.module_id}
                    type="button"
                    role="menuitem"
                    className="chrome-menu-item"
                    onClick={() => onAddModule(m.module_id)}
                  >
                    {m.label}
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>

      {loading ? (
        <p className="muted" data-testid="project-composition-loading" aria-busy="true">
          Loading worksurface&#8230;
        </p>
      ) : error ? (
        <Card>
          <p style={{ margin: 0, color: "var(--danger)" }} data-testid="project-composition-error">
            {error}
          </p>
          <button type="button" onClick={() => void load()} style={{ marginTop: 8 }}>
            Retry
          </button>
        </Card>
      ) : regions.length === 0 ? (
        <div className="worksurface-empty-canvas" data-testid="project-composition-empty">
          <h2 className="worksurface-empty-title">A blank worksurface</h2>
          <p className="worksurface-empty-subtitle">
            Start with a note, drop in an optional starter template, or browse the Addon Library.
          </p>
          <div className="worksurface-empty-chips">
            <button
              type="button"
              className="home-chip"
              disabled={busyId !== null}
              onClick={() => onAddModule("note")}
            >
              <FileText size={14} strokeWidth={1.7} aria-hidden="true" />
              <span>Add Note</span>
            </button>
            {STARTER_TAB_TEMPLATES.map((tpl) => (
              <button
                key={tpl.id}
                type="button"
                className="home-chip"
                disabled={busyId !== null}
                onClick={() => void applyStarterTemplate(tpl)}
                title={tpl.tagline}
              >
                <span>{tpl.title}</span>
              </button>
            ))}
            <button
              type="button"
              className="home-chip"
              onClick={() => openAddonLibrary()}
            >
              <Blocks size={14} strokeWidth={1.7} aria-hidden="true" />
              <span>Browse Addon Library</span>
            </button>
          </div>
        </div>
      ) : (
        <CompositionRenderer
          scope={scope}
          regions={regions}
          sections={[]}
          busyId={busyId}
          configuringId={configuringId}
          onTogglePin={onTogglePin}
          onConfigure={(region) => setConfiguringId(region.id)}
          onConfigureSave={(region, config) => {
            setConfiguringId(null);
            void control("save the configuration", region.id, () =>
              apiPost<HomeLayout & { ok: boolean }>(
                regionControlPath(scope, region.id, "configure"),
                { config, expectedRevision: layout?.revision },
              ),
            );
          }}
          onConfigureCancel={() => setConfiguringId(null)}
          onMove={(region, position) => {
            void control("move the widget", region.id, () =>
              apiPost<HomeLayout & { ok: boolean }>(
                regionControlPath(scope, region.id, "move"),
                { position, expectedRevision: layout?.revision },
              ),
            );
          }}
          onResize={(region, size) => {
            void control("resize the widget", region.id, () =>
              apiPost<HomeLayout & { ok: boolean }>(
                regionControlPath(scope, region.id, "resize"),
                { size, expectedRevision: layout?.revision },
              ),
            );
          }}
          onRemove={(region) => {
            void control("remove the widget", region.id, () =>
              apiDelete<HomeLayout & { ok: boolean }>(
                `${removeRegionPath(scope, region.id)}?expectedRevision=${layout?.revision ?? 0}`,
              ),
            );
          }}
          onDismiss={(region) => {
            if (layout == null || region.pinned) return;
            void control("dismiss the adaptive widget", region.id, async () => {
              try {
                await apiPost(projectPreferencesPath(workspaceId, projectId), {
                  module: moduleForRegion(region),
                  preference: "dismiss",
                  reason: "user_not_this",
                });
              } catch {
                // Best-effort preference recording; still remove the unpinned slot below.
              }
              return apiDelete<HomeLayout & { ok: boolean }>(
                `${removeRegionPath(scope, region.id)}?expectedRevision=${layout.revision}`,
              );
            });
          }}
          onOpen={onOpen}
        />
      )}
    </section>
  );
}
