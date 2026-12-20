import { type FormEvent, type ReactNode, useEffect, useId, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { apiGet } from "../lib/api";
import { isProjectPath } from "../lib/projects";
import { type PersonaTemplateOption } from "../lib/workspacePersonas";
import { useToast } from "./shared";
import { useAuthorizedAction } from "./Elevation";
import { useWorkspaces } from "../context/WorkspaceContext";

function ChevronDownIcon({ size = 13 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="m6 9 6 6 6-6" />
    </svg>
  );
}

function PlusIcon({ size = 14 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M5 12h14" />
      <path d="M12 5v14" />
    </svg>
  );
}

function CheckIcon({ size = 14 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M20 6 9 17l-5-5" />
    </svg>
  );
}

/** Compact Workspace switcher dropdown in the Chrome top bar.
 * Houses workspace switching, workspace creation (backed by
 * GET /v1/workspaces/persona-templates), archived workspace restore, and
 * subtle workspace-level controls (Share, Agent persona, Tools, New persona)
 * so the top tab strip stays calm and uncluttered. */
export function WorkspaceTabs({ menuExtras }: { menuExtras?: ReactNode }) {
  const toast = useToast();
  const authorizedAction = useAuthorizedAction();
  const navigate = useNavigate();
  const location = useLocation();
  const {
    workspaces,
    activeWorkspaceId,
    activeWorkspace,
    selectWorkspace,
    createWorkspace,
    archiveWorkspace,
    refresh,
    ready,
    status,
  } = useWorkspaces();

  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [showArchived, setShowArchived] = useState(false);
  const [restoring, setRestoring] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [personaTemplates, setPersonaTemplates] = useState<PersonaTemplateOption[]>([]);
  const [personaTemplateId, setPersonaTemplateId] = useState("");
  const [templatesPending, setTemplatesPending] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const wrapRef = useRef<HTMLDivElement>(null);
  const createInputRef = useRef<HTMLInputElement>(null);
  const nameInputId = useId();

  useEffect(() => {
    if (!open) return;
    const onDocClick = (event: MouseEvent) => {
      const target = event.target as Element | null;
      if (target?.closest?.(".persona-wizard-overlay")) return;
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node)) {
        setOpen(false);
        setCreating(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        if (document.querySelector(".persona-wizard-overlay")) return;
        setOpen(false);
        setCreating(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onDocClick);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  function switchToWorkspace(id: string) {
    selectWorkspace(id);
    setOpen(false);
    setCreating(false);
    if (isProjectPath(location.pathname)) navigate("/home");
  }

  useEffect(() => {
    if (!creating) return;
    let cancelled = false;
    (async () => {
      try {
        const options = await apiGet<PersonaTemplateOption[]>("/v1/workspaces/persona-templates");
        if (cancelled) return;
        setPersonaTemplates(options);
        setPersonaTemplateId((current) => current || options[0]?.id || "");
      } catch {
        if (!cancelled) setPersonaTemplates([]);
      } finally {
        if (!cancelled) setTemplatesPending(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [creating]);

  function openCreate() {
    setOpen(true);
    if (!creating) {
      setTemplatesPending(true);
      setCreating(true);
      window.setTimeout(() => createInputRef.current?.focus(), 0);
    }
  }

  if (!ready) {
    return (
      <div className="chrome-ws-wrap" data-testid="workspace-tabs-skeleton" role="status" aria-busy="true" aria-label="Loading workspaces">
        <div aria-hidden="true" className="skeleton workspace-tab-skeleton" style={{ width: 132, height: 28, borderRadius: 999 }} />
      </div>
    );
  }

  if (status === "error") {
    return (
      <div className="chrome-ws-wrap">
        <span role="alert" className="workspace-tab-error">
          Couldn&#39;t load your workspaces.
          <button type="button" onClick={() => void refresh()}>
            Retry
          </button>
        </span>
      </div>
    );
  }

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    const trimmed = name.trim();
    if (!trimmed || !personaTemplateId || busy) return;
    setBusy(true);
    setError(null);
    try {
      const created = await createWorkspace({
        name: trimmed,
        persona_template_id: personaTemplateId,
      });
      setName("");
      setCreating(false);
      setOpen(false);
      if (isProjectPath(location.pathname)) navigate("/home");
      toast(`Created workspace "${created.name}"`, "ok");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create workspace");
    } finally {
      setBusy(false);
    }
  }

  const archived = workspaces.filter((w) => w.active === false);
  const live = workspaces.filter((w) => w.active !== false);

  async function handleRestore(id: string, wsName: string) {
    if (restoring) return;
    setRestoring(id);
    setError(null);
    try {
      await authorizedAction("workspaces.write", () => archiveWorkspace(id, true));
      switchToWorkspace(id);
      toast(`Restored workspace "${wsName}"`, "ok");
      if (archived.length === 1) setShowArchived(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to restore workspace");
    } finally {
      setRestoring(null);
    }
  }

  const label = activeWorkspace?.name ?? (live.length === 0 ? "Create workspace" : "Workspaces");

  return (
    <div className="chrome-ws-wrap" ref={wrapRef}>
      <button
        type="button"
        className={`chrome-ws-pill${open ? " open" : ""}`}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={`Workspace switcher: ${label}`}
        data-testid="workspace-switcher-btn"
        onClick={() => setOpen((v) => !v)}
        title={activeWorkspace ? `${activeWorkspace.name} (${activeWorkspace.persona_template_id})` : label}
      >
        <span className="chrome-ws-pill-text">{label}</span>
        <ChevronDownIcon size={13} />
      </button>

      <div
        className="chrome-ws-popover"
        role="region"
        aria-label="Workspaces"
        hidden={!open}
      >
        <div className="chrome-ws-section-label">Workspaces</div>
        {live.length === 0 && !creating ? (
          <div className="chrome-ws-empty workspace-empty" role="status">
            <p>
              No workspaces yet — a workspace is one persona with its own projects, agent context,
              and appearance.
            </p>
            <button type="button" className="chrome-ws-create-btn workspace-empty-create" onClick={openCreate}>
              <PlusIcon size={14} />
              <span>Create workspace</span>
            </button>
          </div>
        ) : (
            <div className="chrome-ws-list" role="tablist" aria-label="Workspaces">
              {live.map((w) => {
                const selected = w.id === activeWorkspaceId;
                return (
                  <button
                    key={w.id}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    className={`chrome-ws-item${selected ? " active" : ""}`}
                    onClick={() => switchToWorkspace(w.id)}
                    title={`${w.name} (${w.persona_template_id})`}
                  >
                    <span className="chrome-ws-item-name">{w.name}</span>
                    {selected && <CheckIcon size={14} />}
                  </button>
                );
              })}
            </div>
          )}

          {!creating ? (
            <button
              type="button"
              className="chrome-ws-new-trigger"
              onClick={openCreate}
              aria-label="New workspace"
            >
              <PlusIcon size={14} />
              <span>New workspace</span>
            </button>
          ) : (
            <form onSubmit={(e) => void handleCreate(e)} className="chrome-ws-create-form">
              <label htmlFor={nameInputId} className="chrome-popover-label">
                <span className="sr-only">New workspace name</span>
                <input
                  id={nameInputId}
                  ref={createInputRef}
                  value={name}
                  disabled={busy}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="Workspace name"
                  aria-label="New workspace name"
                />
              </label>
              <fieldset className="workspace-persona-picker" disabled={busy}>
                <legend>Persona</legend>
                {templatesPending ? (
                  <div data-testid="persona-skeleton" aria-busy="true">
                    <div aria-hidden="true" style={{ display: "flex", flexDirection: "column", gap: 4 }}>
                      {[0, 1].map((i) => (
                        <div key={i} className="skeleton workspace-persona-skeleton-row" />
                      ))}
                    </div>
                    <span className="workspace-persona-none">Loading personas&#8230;</span>
                  </div>
                ) : (
                  <>
                    {personaTemplates.length === 0 && (
                      <span className="workspace-persona-none">No personas available</span>
                    )}
                    {personaTemplates.map((p) => {
                      const radioId = `ws-persona-${p.id}`;
                      return (
                        <label
                          key={p.id}
                          htmlFor={radioId}
                          className={`workspace-persona-option${p.id === personaTemplateId ? " selected" : ""}`}
                        >
                          <input
                            id={radioId}
                            type="radio"
                            name="persona_template"
                            value={p.id}
                            checked={p.id === personaTemplateId}
                            onChange={() => setPersonaTemplateId(p.id)}
                            aria-label={p.display_name}
                          />
                          <span className="workspace-persona-name">{p.display_name}</span>
                          <span className="workspace-persona-tagline">{p.tagline}</span>
                        </label>
                      );
                    })}
                  </>
                )}
              </fieldset>
              <div className="workspace-tab-new-actions">
                <button type="submit" disabled={busy || !name.trim() || !personaTemplateId}>
                  Create
                </button>
                <button
                  type="button"
                  onClick={() => {
                    setCreating(false);
                    setName("");
                  }}
                >
                  Cancel
                </button>
              </div>
            </form>
          )}

          {archived.length > 0 && (
            <div className="chrome-ws-archived">
              <button
                type="button"
                className="chrome-ws-archived-toggle"
                onClick={() => setShowArchived((v) => !v)}
                aria-expanded={showArchived}
              >
                Archived ({archived.length})
              </button>
              {showArchived && (
                <ul className="chrome-ws-archived-list" aria-label="Archived workspaces">
                  {archived.map((w) => (
                    <li key={w.id}>
                      <span title={w.name}>{w.name}</span>
                      <button
                        type="button"
                        disabled={restoring !== null}
                        onClick={() => void handleRestore(w.id, w.name)}
                        aria-label={`Restore ${w.name}`}
                      >
                        Restore
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {menuExtras && <div className="chrome-ws-divider" />}
          {menuExtras}

          {error && (
            <div role="alert" className="workspace-tab-error" style={{ marginTop: 8 }}>
              {error}
            </div>
          )}
      </div>
    </div>
  );
}
