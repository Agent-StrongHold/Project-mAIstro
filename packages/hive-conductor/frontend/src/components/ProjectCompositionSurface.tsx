// Project GitHub source & adaptive worksurface controls (#2808).
//
// Sits alongside the canonical ProjectComposition runtime inside ProjectHost:
// - the Project's authorized GitHub repository binding control (never a raw URL
//   passed from a widget config), and
// - the typed read-only adaptive request bar ("Bring up the PRs linked to this
//   issue", "Show the failing checks for this head") that reuses matching
//   adaptive regions and leaves prior regions visible.

import { useCallback, useEffect, useState, type FormEvent } from "react";
import { ApiError } from "../lib/api";
import { type ProjectGitHubBinding, bindProjectGitHubRepo, fetchProjectGitHubBinding, revokeProjectGitHubBinding, submitAdaptiveGitHubRequest } from "../lib/githubWorksurface";
import { Card, useToast } from "./shared";

const inputStyle = {
  padding: "6px 10px",
  borderRadius: "var(--radius-sm, 12px)",
  border: "1px solid var(--border-soft)",
  background: "var(--surface-warm)",
  color: "var(--fg)",
  fontSize: "var(--text-sm, 13px)",
} as const;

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
  onCompositionUpdated,
}: {
  workspaceId: string;
  projectId: string;
  canManage: boolean;
  onCompositionUpdated?: () => void;
}) {
  const toast = useToast();

  const [binding, setBinding] = useState<ProjectGitHubBinding | null>(null);
  const [repoInput, setRepoInput] = useState("");
  const [promptInput, setPromptInput] = useState("");
  const [bindingBusy, setBindingBusy] = useState(false);
  const [promptBusy, setPromptBusy] = useState(false);
  const [promptNotice, setPromptNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const bindRes = await fetchProjectGitHubBinding(workspaceId, projectId);
      setBinding(bindRes.binding);
      if (bindRes.binding) {
        setRepoInput(bindRes.binding.repo_full_name);
      }
    } catch {
      // Non-fatal: binding read may be absent when GitHub integration is unconfigured.
    }
  }, [workspaceId, projectId]);

  useEffect(() => {
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [load]);

  async function handleBindRepo(e: FormEvent) {
    e.preventDefault();
    const trimmed = repoInput.trim();
    if (!trimmed || bindingBusy) return;
    setBindingBusy(true);
    try {
      const res = await bindProjectGitHubRepo(workspaceId, projectId, trimmed, false);
      setBinding(res.binding);
      toast(`Bound ${res.binding.repo_full_name}`, "ok");
      onCompositionUpdated?.();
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
      onCompositionUpdated?.();
    } catch (err) {
      toast(err instanceof ApiError ? err.message : "Could not revoke binding.", "error");
    } finally {
      setBindingBusy(false);
    }
  }

  async function handleAdaptivePrompt(e: FormEvent) {
    e.preventDefault();
    const trimmed = promptInput.trim();
    if (!trimmed || promptBusy) return;
    setPromptBusy(true);
    setPromptNotice(null);
    try {
      const res = await submitAdaptiveGitHubRequest(workspaceId, projectId, { prompt: trimmed });
      setPromptNotice(
        res.reused
          ? `Reused ${res.module} (${res.audit_ref}).`
          : `Added ${res.module} (${res.audit_ref}).`,
      );
      setPromptInput("");
      onCompositionUpdated?.();
    } catch (err) {
      setPromptNotice(
        err instanceof ApiError ? err.message : "Could not process worksurface request.",
      );
    } finally {
      setPromptBusy(false);
    }
  }

  return (
    <section
      aria-label="Project GitHub source"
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
    </section>
  );
}
