// Project composition host surface (#2808).
//
// Mounts the shared CompositionRenderer inside ProjectHost alongside:
// - the Project's authorized GitHub repository binding control (never a raw URL
//   passed from a widget config),
// - the manual Add Widget picker (including GitHub Issues, Change Inspector,
//   and Checks), and
// - the typed read-only adaptive request bar ("Bring up the PRs linked to this
//   issue", "Show the failing checks for this head") that reuses matching
//   adaptive regions and leaves prior regions visible.

import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { useNavigate } from "react-router-dom";
import { ApiError, apiDelete, apiPost } from "../lib/api";
import { type CompositionScope, ADDABLE_MODULES, addRegionPath, regionControlPath, removeRegionPath } from "../lib/composition";
import { type ProjectGitHubBinding, bindProjectGitHubRepo, fetchProjectComposition, fetchProjectGitHubBinding, projectPinPath, revokeProjectGitHubBinding, submitAdaptiveGitHubRequest } from "../lib/githubWorksurface";
import type { HomeLayout, HomeRegion } from "../lib/home";
import { CompositionRenderer } from "./CompositionRenderer";
import { Card, useToast } from "./shared";

const inputStyle = {
  padding: "6px 10px",
  borderRadius: "var(--radius-sm, 12px)",
  border: "1px solid var(--border-soft)",
  background: "var(--surface-warm)",
  color: "var(--fg)",
  fontSize: "var(--text-sm, 13px)",
} as const;

const PROJECT_ADDABLE_MODULES = ADDABLE_MODULES.filter(
  (mod) => mod.module_id.startsWith("github-") || mod.module_id === "note",
);

const actionButtonStyle = {
  padding: "6px 12px",
  borderRadius: "var(--radius-sm, 12px)",
  border: "1px solid var(--border-soft)",
  background: "var(--surface)",
  color: "var(--fg)",
  cursor: "pointer",
  fontSize: "var(--text-sm, 13px)",
} as const;

export function ProjectCompositionSurface({
  workspaceId,
  projectId,
  canManage,
}: {
  workspaceId: string;
  projectId: string;
  canManage: boolean;
}) {
  const navigate = useNavigate();
  const toast = useToast();
  const scope = useMemo<CompositionScope>(
    () => ({ host: "project", workspaceId, projectId }),
    [workspaceId, projectId],
  );

  const [layout, setLayout] = useState<HomeLayout | null>(null);
  const [binding, setBinding] = useState<ProjectGitHubBinding | null>(null);
  const [repoInput, setRepoInput] = useState("");
  const [promptInput, setPromptInput] = useState("");
  const [addModule, setAddModule] = useState<string>("github-issues");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [configuringId, setConfiguringId] = useState<string | null>(null);
  const [bindingBusy, setBindingBusy] = useState(false);
  const [promptBusy, setPromptBusy] = useState(false);
  const [promptNotice, setPromptNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [comp, bindRes] = await Promise.all([
        fetchProjectComposition(workspaceId, projectId),
        fetchProjectGitHubBinding(workspaceId, projectId),
      ]);
      setLayout({
        revision: comp.revision,
        updatedAt: comp.updatedAt,
        regions: comp.regions,
      });
      setBinding(bindRes.binding);
      if (bindRes.binding) {
        setRepoInput(bindRes.binding.repo_full_name);
      }
      setError(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load Project worksurface.");
    } finally {
      setLoading(false);
    }
  }, [workspaceId, projectId]);

  useEffect(() => {
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [load]);

  const regions = useMemo(() => {
    const list = layout?.regions ?? [];
    return [...list].sort((a, b) => a.position - b.position || a.id.localeCompare(b.id));
  }, [layout]);

  const runControl = useCallback(
    async (label: string, regionId: string, send: () => Promise<HomeLayout & { ok?: boolean }>) => {
      if (!layout) return;
      setBusyId(regionId);
      try {
        const result = await send();
        setLayout({
          revision: result.revision,
          updatedAt: result.updatedAt,
          regions: result.regions,
        });
      } catch (err) {
        toast(err instanceof ApiError ? err.message : `Couldn't ${label}.`, "error");
        await load();
      } finally {
        setBusyId(null);
      }
    },
    [layout, toast, load],
  );

  async function handleBindRepo(e: FormEvent) {
    e.preventDefault();
    const trimmed = repoInput.trim();
    if (!trimmed || bindingBusy) return;
    setBindingBusy(true);
    try {
      const res = await bindProjectGitHubRepo(workspaceId, projectId, trimmed, false);
      setBinding(res.binding);
      toast(`Bound ${res.binding.repo_full_name}`, "ok");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Could not bind repository.", "error");
    } finally {
      setBindingBusy(false);
    }
  }

  async function handleRevokeBinding() {
    if (bindingBusy) return;
    setBindingBusy(true);
    try {
      await revokeProjectGitHubBinding(workspaceId, projectId);
      setBinding(null);
      setRepoInput("");
      toast("Revoked GitHub repository binding", "ok");
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Could not revoke binding.", "error");
    } finally {
      setBindingBusy(false);
    }
  }

  async function handleAddWidget() {
    if (!layout) return;
    const isGitHub = addModule.startsWith("github-");
    const resourceType = isGitHub && binding ? "github_repo" : "none";
    const resourceId = isGitHub && binding ? binding.repo_full_name : null;
    await runControl("add widget", "add", () =>
      apiPost<HomeLayout & { ok: boolean }>(addRegionPath(scope), {
        module: addModule,
        resourceType,
        resourceId,
        expectedRevision: layout.revision,
      }),
    );
  }

  async function handleAdaptivePrompt(e: FormEvent) {
    e.preventDefault();
    const trimmed = promptInput.trim();
    if (!trimmed || promptBusy) return;
    setPromptBusy(true);
    setPromptNotice(null);
    try {
      const res = await submitAdaptiveGitHubRequest(workspaceId, projectId, { prompt: trimmed });
      setLayout((prev) => ({
        revision: res.revision,
        updatedAt: prev?.updatedAt ?? new Date().toISOString(),
        regions: res.regions,
      }));
      setPromptNotice(
        res.reused
          ? `Reused ${res.module} (${res.audit_ref}).`
          : `Added ${res.module} (${res.audit_ref}).`,
      );
      setPromptInput("");
    } catch (err) {
      setPromptNotice(
        err instanceof ApiError ? err.message : "Could not process worksurface request.",
      );
    } finally {
      setPromptBusy(false);
    }
  }

  const onTogglePin = (region: HomeRegion) => {
    if (!layout) return;
    setBusyId(region.id);
    apiPost<{ ok: boolean; revision: number; region: HomeRegion | null }>(
      projectPinPath(workspaceId, projectId, region.id),
      { pinned: !region.pinned, expectedRevision: layout.revision },
    )
      .then((res) => {
        setLayout((prev) => {
          if (!prev) return prev;
          return {
            ...prev,
            revision: res.revision,
            regions: prev.regions.map((r) =>
              r.id === region.id && res.region
                ? { ...r, ...res.region }
                : r.id === region.id
                  ? { ...r, pinned: !region.pinned }
                  : r,
            ),
          };
        });
      })
      .catch(async (err) => {
        toast(err instanceof ApiError ? err.message : "Couldn't update pin.", "error");
        await load();
      })
      .finally(() => setBusyId(null));
  };

  return (
    <section
      aria-label="Project worksurface"
      data-testid="project-composition-surface"
      style={{ display: "grid", gap: 12, marginTop: 16 }}
    >
      <Card>
        <div style={{ display: "grid", gap: 10 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8, flexWrap: "wrap" }}>
            <div>
              <h2 style={{ margin: 0, fontSize: "var(--text-lg, 16px)", color: "var(--fg)" }}>
                Worksurface &amp; GitHub source
              </h2>
              <p style={{ margin: "2px 0 0", fontSize: "var(--text-xs, 12px)", color: "var(--muted)" }}>
                {binding
                  ? `Bound repository: ${binding.repo_full_name} (read-only governed tool boundary)`
                  : "No GitHub repository bound to this Project yet."}
              </p>
            </div>
            {canManage && (
              <form onSubmit={(e) => void handleBindRepo(e)} style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
                <input
                  value={repoInput}
                  onChange={(e) => setRepoInput(e.target.value)}
                  placeholder="owner/repo"
                  aria-label="GitHub repository (owner/name)"
                  style={inputStyle}
                />
                <button type="submit" disabled={bindingBusy || !repoInput.trim()} style={actionButtonStyle}>
                  {binding ? "Update repo" : "Bind repo"}
                </button>
                {binding && (
                  <button type="button" disabled={bindingBusy} onClick={() => void handleRevokeBinding()} style={actionButtonStyle}>
                    Unbind
                  </button>
                )}
              </form>
            )}
          </div>

          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", justifyContent: "space-between" }}>
            {canManage && (
              <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
                <select
                  aria-label="Add widget module"
                  value={addModule}
                  onChange={(e) => setAddModule(e.target.value)}
                  style={inputStyle}
                >
                  {PROJECT_ADDABLE_MODULES.map((mod) => (
                    <option key={mod.module_id} value={mod.module_id}>
                      {mod.label}
                    </option>
                  ))}
                </select>
                <button type="button" onClick={() => void handleAddWidget()} disabled={busyId !== null} style={actionButtonStyle}>
                  Add widget
                </button>
              </div>
            )}

            <form onSubmit={(e) => void handleAdaptivePrompt(e)} style={{ display: "flex", gap: 6, flex: 1, minWidth: 260 }}>
              <input
                value={promptInput}
                onChange={(e) => setPromptInput(e.target.value)}
                placeholder="Ask worksurface (e.g. Bring up the PRs linked to issue #42)"
                aria-label="Ask Project worksurface"
                style={{ ...inputStyle, flex: 1 }}
              />
              <button
                type="submit"
                disabled={promptBusy || !promptInput.trim()}
                style={{
                  ...actionButtonStyle,
                  background: "var(--accent)",
                  color: "var(--accent-on)",
                }}
              >
                {promptBusy ? "Working…" : "Ask"}
              </button>
            </form>
          </div>

          {promptNotice && (
            <p role="status" data-testid="github-adaptive-notice" style={{ margin: 0, fontSize: "var(--text-xs, 12px)", color: "var(--muted)" }}>
              {promptNotice}
            </p>
          )}
        </div>
      </Card>

      {loading && (
        <p style={{ margin: 0, fontSize: "var(--text-sm, 13px)", color: "var(--muted)" }}>
          Loading Project widgets…
        </p>
      )}
      {error && (
        <p role="alert" style={{ margin: 0, fontSize: "var(--text-sm, 13px)", color: "var(--face-error-fg)" }}>
          {error}
        </p>
      )}
      {!loading && !error && regions.length === 0 && (
        <p style={{ margin: 0, fontSize: "var(--text-sm, 13px)", color: "var(--muted)" }}>
          No widgets on this Project yet — add one above or ask the worksurface to open GitHub issues, linked PRs, or checks.
        </p>
      )}
      {!loading && !error && regions.length > 0 && (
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
            void runControl("save configuration", region.id, () =>
              apiPost<HomeLayout & { ok: boolean }>(
                regionControlPath(scope, region.id, "configure"),
                { config, expectedRevision: layout?.revision },
              ),
            );
          }}
          onConfigureCancel={() => setConfiguringId(null)}
          onMove={(region, position) =>
            void runControl("move widget", region.id, () =>
              apiPost<HomeLayout & { ok: boolean }>(regionControlPath(scope, region.id, "move"), {
                position,
                expectedRevision: layout?.revision,
              }),
            )
          }
          onResize={(region, size) =>
            void runControl("resize widget", region.id, () =>
              apiPost<HomeLayout & { ok: boolean }>(regionControlPath(scope, region.id, "resize"), {
                size,
                expectedRevision: layout?.revision,
              }),
            )
          }
          onRemove={(region) =>
            void runControl("remove widget", region.id, () =>
              apiDelete<HomeLayout & { ok: boolean }>(
                `${removeRegionPath(scope, region.id)}?expectedRevision=${layout?.revision ?? 0}`,
              ),
            )
          }
          onOpen={(href) => navigate(href)}
        />
      )}
    </section>
  );
}
