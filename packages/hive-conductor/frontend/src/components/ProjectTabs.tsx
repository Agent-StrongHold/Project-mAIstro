import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { Folder, Plus } from "lucide-react";
import { isProjectPath, projectPath, splitProjectPath } from "../lib/projects";
import { useProjects } from "../context/ProjectContext";
import { useAuthorization } from "../context/AuthorizationContext";
import { useToast } from "./shared";
import { useAuthorizedAction } from "./Elevation";

/** Browser-style canonical Project tabs inside the Chrome top tab strip (#2553).
 * Every tab is a real Project from the canonical scope tree of the active
 * Workspace. Active tabs connect seamlessly into the canvas surface below. */
export function ProjectTabs() {
  const toast = useToast();
  const authorizedAction = useAuthorizedAction();
  const authorization = useAuthorization();
  const navigate = useNavigate();
  const location = useLocation();
  const { root, children, status, refresh, createProject } = useProjects();
  const [creating, setCreating] = useState(false);
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const createInputRef = useRef<HTMLInputElement>(null);
  const newWrapRef = useRef<HTMLSpanElement>(null);
  const newInputId = useId();

  useEffect(() => {
    if (!creating) return;
    const onDocClick = (event: MouseEvent) => {
      if (newWrapRef.current && !newWrapRef.current.contains(event.target as Node)) {
        setCreating(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setCreating(false);
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [creating]);

  const urlPath = location.pathname;
  const urlProject = isProjectPath(urlPath) ? splitProjectPath(urlPath) : null;
  const activeProjectId = urlProject
    ? [root, ...children].find((p) => p?.project_id === urlProject.projectId)?.project_id ?? null
    : null;

  const canManage =
    authorization.can("workspaces.write") || authorization.canElevate("workspaces.write");

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || busy || !root) return;
    setBusy(true);
    setError(null);
    try {
      const created = await authorizedAction("workspaces.write", () =>
        createProject(trimmed, root.project_id),
      );
      setName("");
      setCreating(false);
      toast(`Created project "${created.name}"`, "ok");
      navigate(projectPath(created.workspace_id, created.project_id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create project");
    } finally {
      setBusy(false);
    }
  }

  if (status === "idle") {
    return null;
  }

  if (status === "loading") {
    return (
      <div
        data-testid="project-tabs-skeleton"
        role="status"
        aria-busy="true"
        aria-label="Loading projects"
        className="chrome-project-tabs"
      >
        {[0, 1].map((i) => (
          <div key={i} aria-hidden="true" className="skeleton" style={{ width: 92, height: 30, borderRadius: "10px 10px 0 0" }} />
        ))}
      </div>
    );
  }

  if (status === "error") {
    return (
      <span role="alert" className="workspace-tab-error">
        Projects unavailable
        <button type="button" onClick={() => void refresh()}>
          Retry
        </button>
      </span>
    );
  }

  if (!root) {
    return (
      <span role="alert" className="workspace-tab-error">
        No Root Project found.
      </span>
    );
  }

  const tabsToShow = children.length > 0 ? [root, ...children] : [root];

  return (
    <div className="chrome-project-tabs" role="tablist" aria-label="Projects">
      {tabsToShow.map((p) => {
        const isActive = activeProjectId === p.project_id;
        return (
          <button
            key={p.project_id}
            type="button"
            role="tab"
            aria-selected={isActive}
            className={`chrome-tab${isActive ? " active" : ""}`}
            onClick={() => navigate(projectPath(p.workspace_id, p.project_id))}
            title={p.is_root ? `${p.name} — workspace root` : p.name}
          >
            <Folder size={13} strokeWidth={1.7} aria-hidden="true" />
            <span className="chrome-tab-label">{p.name}</span>
          </button>
        );
      })}
      {canManage && (
        <span className="chrome-tab-new-wrap" ref={newWrapRef}>
          <button
            type="button"
            className="chrome-tab-add"
            onClick={() => {
              setCreating((v) => {
                if (!v) {
                  window.setTimeout(() => createInputRef.current?.focus(), 0);
                }
                return !v;
              });
            }}
            aria-label="New project tab"
            aria-expanded={creating}
            title="New project tab"
            data-testid="chrome-new-project-tab"
          >
            <Plus size={15} strokeWidth={2} aria-hidden="true" />
          </button>
          {creating && (
            <form onSubmit={(e) => void handleCreate(e)} className="chrome-new-project-popover">
              <label htmlFor={newInputId} className="chrome-popover-label">
                <span>New project tab</span>
                <input
                  id={newInputId}
                  ref={createInputRef}
                  value={name}
                  disabled={busy}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Project name"
                  aria-label="New project name"
                />
              </label>
              <div className="workspace-tab-new-actions">
                <button type="submit" disabled={busy || !name.trim()}>
                  Create
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreating(false);
                    setName("");
                  }}
                  aria-label="Cancel new project"
                >
                  Cancel
                </button>
              </div>
              {error && (
                <span role="alert" className="workspace-tab-error">
                  {error}
                </span>
              )}
            </form>
          )}
        </span>
      )}
    </div>
  );
}
