import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { FolderPlus, Info, MoreHorizontal } from "lucide-react";
import { ApiError } from "../lib/api";
// One line on purpose: the typed-client ratchet reads line starts, so a
// multi-line import would put bare `type <Name>,` specifiers at line starts
// and count them as hand-typed page-local declarations.
import { type HostRefusal, type Project, type ResolvedHost, getProjectById, getProjectChildren, getProjectLineage, isProjectPath, splitProjectPath } from "../lib/projects";
import { useProjects } from "../context/ProjectContext";
import { useWorkspaces } from "../context/WorkspaceContext";
import { useAuthorization } from "../context/AuthorizationContext";
import { useToast } from "../components/shared";
import { useAuthorizedAction } from "../components/Elevation";
import { ProjectComposition } from "../components/ProjectComposition";
import { ProjectCompositionSurface } from "../components/ProjectCompositionSurface";

/** Canonical Project host (#2553).
 * Resolves /w/:workspaceId/p/:projectId against the canonical store, mounts
 * the single ProjectComposition runtime as the primary canvas, and tucks raw
 * ids and nested-project management behind a quiet `Project info` popover. */
export default function ProjectHost() {
  const { workspaceId, projectId } = useParams<{ workspaceId: string; projectId: string }>();
  const location = useLocation();
  const navigate = useNavigate();
  const toast = useToast();
  const authorizedAction = useAuthorizedAction();
  const authorization = useAuthorization();
  const { activeWorkspaceId, selectWorkspace } = useWorkspaces();
  const { contextEpoch, createProject, renameProject, deleteProject } = useProjects();

  const [resolved, setResolved] = useState<ResolvedHost | null>(null);
  const [refusal, setRefusal] = useState<HostRefusal | null>(null);
  const [loading, setLoading] = useState(true);
  const [compositionEpoch, setCompositionEpoch] = useState(0);
  // Rapid-switch and revocation isolation: only the newest resolve may
  // commit, and a stale answer never clears a newer one's refusal.
  const resolveSeq = useRef(0);

  const canManage =
    authorization.can("workspaces.write") || authorization.canElevate("workspaces.write");

  const pathProject = isProjectPath(location.pathname) ? splitProjectPath(location.pathname) : null;

  const routeWorkspaceRef = useRef<string | null>(null);
  useEffect(() => {
    if (!workspaceId || routeWorkspaceRef.current === workspaceId) return;
    routeWorkspaceRef.current = workspaceId;
    if (activeWorkspaceId !== workspaceId) {
      selectWorkspace(workspaceId);
    }
  }, [workspaceId, activeWorkspaceId, selectWorkspace]);

  const resolve = useCallback(async () => {
    if (!workspaceId || !projectId) {
      setRefusal({ kind: "error", message: "This link does not name a project." });
      setLoading(false);
      return;
    }
    const seq = ++resolveSeq.current;
    setLoading(true);
    setRefusal(null);
    try {
      const project = await getProjectById(workspaceId, projectId);
      const [lineage, kids] = await Promise.all([
        getProjectLineage(workspaceId, projectId),
        getProjectChildren(workspaceId, projectId),
      ]);
      if (seq !== resolveSeq.current) return;
      setResolved({ project, lineage, childProjects: kids });
      setLoading(false);
    } catch (err) {
      if (seq !== resolveSeq.current) return;
      setResolved(null);
      if (err instanceof ApiError && (err.status === 404 || err.status === 403)) {
        setRefusal({
          kind: "unauthorized",
          status: err.status,
          message:
            "This project doesn't exist, or you no longer have access to it. Ask a workspace owner if you think that's wrong.",
        });
      } else {
        setRefusal({
          kind: "error",
          message: err instanceof Error ? err.message : "Couldn't load this project.",
        });
      }
      setLoading(false);
    }
  }, [workspaceId, projectId]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (cancelled) return;
      await resolve();
    })();
    return () => {
      cancelled = true;
    };
  }, [resolve, contextEpoch]);

  if (!pathProject || !workspaceId || !projectId) {
    return <ProjectHostRefusal refusal={{ kind: "error", message: "This link does not name a project." }} />;
  }

  if (loading) {
    return (
      <div data-testid="project-host-loading" role="status" aria-busy="true" className="project-canvas">
        <h1>Resolving project&#8230;</h1>
        <p className="muted">Checking this project against the workspace&#39;s canonical projects.</p>
      </div>
    );
  }

  if (refusal) {
    return <ProjectHostRefusal refusal={refusal} />;
  }

  if (!resolved) {
    return <ProjectHostRefusal refusal={{ kind: "error", message: "Couldn't load this project." }} />;
  }

  const { project, lineage } = resolved;

  async function handleRename(e: FormEvent, nextName: string) {
    e.preventDefault();
    const trimmed = nextName.trim();
    if (!trimmed) return;
    try {
      const updated = await authorizedAction("workspaces.write", () =>
        renameProject(project.project_id, trimmed),
      );
      void resolve();
      toast(`Renamed to "${updated.name}"`, "ok");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Rename failed", "error");
    }
  }

  return (
    <div className="project-canvas" data-testid="project-host" data-project-id={project.project_id}>
      {lineage.length > 1 && (
        <nav aria-label="Project lineage" className="project-lineage">
          {lineage.map((node, i) => (
            <span key={node.project_id}>
              {i > 0 && <span aria-hidden="true" className="project-lineage-sep">/</span>}
              {i === lineage.length - 1 ? (
                <span aria-current="page" className="project-lineage-current">{node.name}</span>
              ) : (
                <Link to={`/w/${encodeURIComponent(node.workspace_id)}/p/${encodeURIComponent(node.project_id)}`}>
                  {node.name}
                </Link>
              )}
            </span>
          ))}
        </nav>
      )}
      <ProjectHeader
        workspaceId={workspaceId}
        project={project}
        childProjects={resolved.childProjects}
        canManage={canManage}
        onRename={handleRename}
        onDelete={async () => {
          if (!canManage) return;
          try {
            await authorizedAction("workspaces.write", () => deleteProject(project.project_id));
            toast(`Deleted "${project.name}"`, "ok");
            navigate("/home");
          } catch (err) {
            toast(err instanceof Error ? err.message : "Delete failed", "error");
          }
        }}
        onCreateChild={async (name: string, parentId: string) => {
          const created = await authorizedAction("workspaces.write", () =>
            createProject(name, parentId),
          );
          toast(`Created project "${created.name}"`, "ok");
          void resolve();
        }}
        onOpenChild={(childId: string) => {
          navigate(`/w/${encodeURIComponent(workspaceId)}/p/${encodeURIComponent(childId)}`);
        }}
      />
      <ProjectComposition
        key={`${workspaceId}:${projectId}:${contextEpoch}:${compositionEpoch}`}
        workspaceId={workspaceId}
        projectId={projectId}
        projectName={project.name}
      />
      <ProjectCompositionSurface
        workspaceId={workspaceId}
        projectId={project.project_id}
        canManage={canManage}
        onCompositionUpdated={() => setCompositionEpoch((n) => n + 1)}
      />
    </div>
  );
}

function ProjectHeader({
  workspaceId,
  project,
  childProjects,
  canManage,
  onRename,
  onDelete,
  onCreateChild,
  onOpenChild,
}: {
  workspaceId: string;
  project: Project;
  childProjects: Project[];
  canManage: boolean;
  onRename: (e: FormEvent, name: string) => void | Promise<void>;
  onDelete: () => void | Promise<void>;
  onCreateChild: (name: string, parentId: string) => Promise<void>;
  onOpenChild: (childId: string) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [infoOpen, setInfoOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const [creatingChild, setCreatingChild] = useState(false);
  const [childName, setChildName] = useState("");
  const [childBusy, setChildBusy] = useState(false);
  const [childError, setChildError] = useState<string | null>(null);

  const renameInputRef = useRef<HTMLInputElement>(null);
  const childInputRef = useRef<HTMLInputElement>(null);
  const infoWrapRef = useRef<HTMLDivElement>(null);
  const menuWrapRef = useRef<HTMLDivElement>(null);
  const childInputId = useId();

  useEffect(() => {
    if (!infoOpen && !menuOpen) return;
    const onDocClick = (event: MouseEvent) => {
      if (infoWrapRef.current && !infoWrapRef.current.contains(event.target as Node)) {
        setInfoOpen(false);
      }
      if (menuWrapRef.current && !menuWrapRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
        setConfirmingDelete(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setInfoOpen(false);
        setMenuOpen(false);
        setConfirmingDelete(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [infoOpen, menuOpen]);

  function openRename() {
    setMenuOpen(false);
    setDraft(project.name);
    window.setTimeout(() => renameInputRef.current?.focus(), 0);
  }

  async function handleCreateChild(e: FormEvent) {
    e.preventDefault();
    const trimmed = childName.trim();
    if (!trimmed || childBusy) return;
    setChildBusy(true);
    setChildError(null);
    try {
      await onCreateChild(trimmed, project.project_id);
      setChildName("");
      setCreatingChild(false);
    } catch (err) {
      setChildError(err instanceof Error ? err.message : "Failed to create project");
    } finally {
      setChildBusy(false);
    }
  }

  return (
    <header className="project-host-header">
      <div className="project-host-title-row">
        {draft !== null ? (
          <form
            className="project-host-rename-form"
            onSubmit={(e) => {
              void onRename(e, draft);
              setDraft(null);
            }}
          >
            <input
              ref={renameInputRef}
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              aria-label="Project name"
            />
            <button type="submit" disabled={!draft.trim()}>Save</button>
            <button type="button" onClick={() => setDraft(null)} aria-label="Cancel rename">
              &#x2715;
            </button>
          </form>
        ) : (
          <h1 className="project-host-title">{project.name}</h1>
        )}
      </div>

      <div className="project-host-header-controls">
        <div className="project-popover-wrap" ref={infoWrapRef}>
          <button
            type="button"
            className="project-subtle-btn"
            aria-expanded={infoOpen}
            aria-haspopup="dialog"
            data-testid="project-info-trigger"
            onClick={() => {
              setMenuOpen(false);
              setInfoOpen((v) => !v);
            }}
          >
            <Info size={14} strokeWidth={1.7} aria-hidden="true" />
            <span>Project info</span>
          </button>

          {infoOpen && (
            <div
              className="project-info-popover"
              role="region"
              aria-label="Project details"
              data-testid="project-info-popover"
            >
              <div className="project-info-heading">Project metadata</div>
              <dl className="project-info-dl">
                <dt>Workspace</dt>
                <dd>{workspaceId}</dd>
                <dt>Project id</dt>
                <dd data-testid="project-host-id">{project.project_id}</dd>
                {!project.is_root && (
                  <>
                    <dt>Created</dt>
                    <dd>{new Date(project.created_at).toLocaleString()}</dd>
                  </>
                )}
              </dl>

              <div className="project-info-divider" />
              <div className="project-info-heading">Nested projects ({childProjects.length})</div>
              {childProjects.length === 0 && !creatingChild && (
                <p className="project-info-muted">No nested projects yet.</p>
              )}
              {childProjects.length > 0 && (
                <ul className="project-info-child-list">
                  {childProjects.map((child) => (
                    <li key={child.project_id}>
                      <button
                        type="button"
                        className="chrome-menu-item"
                        onClick={() => {
                          setInfoOpen(false);
                          onOpenChild(child.project_id);
                        }}
                      >
                        {child.name}
                      </button>
                    </li>
                  ))}
                </ul>
              )}
              {canManage && !creatingChild && (
                <button
                  type="button"
                  className="project-info-add-child"
                  onClick={() => {
                    setCreatingChild(true);
                    window.setTimeout(() => childInputRef.current?.focus(), 0);
                  }}
                >
                  <FolderPlus size={14} strokeWidth={1.7} aria-hidden="true" />
                  <span>New nested project</span>
                </button>
              )}
              {canManage && creatingChild && (
                <form onSubmit={(e) => void handleCreateChild(e)} className="project-info-child-form">
                  <label htmlFor={childInputId} className="chrome-popover-label">
                    <span className="sr-only">New nested project name</span>
                    <input
                      id={childInputId}
                      ref={childInputRef}
                      value={childName}
                      disabled={childBusy}
                      onChange={(e) => setChildName(e.target.value)}
                      placeholder="Nested project name"
                      aria-label="New nested project name"
                    />
                  </label>
                  <div className="workspace-tab-new-actions">
                    <button type="submit" disabled={childBusy || !childName.trim()}>Create</button>
                    <button
                      type="button"
                      onClick={() => {
                        setCreatingChild(false);
                        setChildName("");
                      }}
                      aria-label="Cancel new nested project"
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              )}
              {childError && (
                <span role="alert" className="workspace-tab-error">
                  {childError}
                </span>
              )}
            </div>
          )}
        </div>

        {canManage && (
          <div className="project-popover-wrap" ref={menuWrapRef}>
            <button
              type="button"
              className="project-subtle-btn"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              aria-label={`Project actions for ${project.name}`}
              onClick={() => {
                setInfoOpen(false);
                setMenuOpen((v) => !v);
              }}
            >
              <MoreHorizontal size={15} strokeWidth={1.8} aria-hidden="true" />
            </button>
            {menuOpen && (
              <div className="widget-overflow-menu" role="menu" aria-label="Project actions">
                <button
                  type="button"
                  role="menuitem"
                  className="chrome-menu-item"
                  onClick={openRename}
                >
                  Rename project
                </button>
                {!project.is_root && (
                  confirmingDelete ? (
                    <div className="project-delete-confirm">
                      <span>Delete this empty project?</span>
                      <div className="workspace-tab-new-actions">
                        <button
                          type="button"
                          className="chrome-menu-item-danger"
                          onClick={() => {
                            setMenuOpen(false);
                            setConfirmingDelete(false);
                            void onDelete();
                          }}
                        >
                          Delete
                        </button>
                        <button type="button" onClick={() => setConfirmingDelete(false)}>
                          Keep
                        </button>
                      </div>
                    </div>
                  ) : (
                    <button
                      type="button"
                      role="menuitem"
                      className="chrome-menu-item chrome-menu-item-danger"
                      onClick={() => setConfirmingDelete(true)}
                    >
                      Delete project
                    </button>
                  )
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </header>
  );
}

function ProjectHostRefusal({ refusal }: { refusal: HostRefusal }) {
  const { workspaces, status } = useWorkspaces();
  const fallback = workspaces.length > 0 ? "home" : null;
  return (
    <div className="project-canvas" data-testid="project-host-refusal" data-refusal-kind={refusal.kind} role="alert">
      <h1>Project unavailable</h1>
      <p>{refusal.message}</p>
      {refusal.kind === "error" && (
        <p className="muted">This is usually a connection problem — try again in a moment.</p>
      )}
      {refusal.kind === "unauthorized" && status === "ready" && workspaces.length === 0 && (
        <p className="muted">You aren&#39;t a member of any workspace yet.</p>
      )}
      {fallback && (
        <p>
          <Link to="/home">Back to Home</Link>
        </p>
      )}
    </div>
  );
}
