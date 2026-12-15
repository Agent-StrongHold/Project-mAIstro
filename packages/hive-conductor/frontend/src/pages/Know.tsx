// Know — the Workspace's knowledge folders (decision D2).
//
// The page projects the canonical folder records the backend owns
// (`/v1/workspaces/{workspace}/knowledge/folders`) and nothing else: it never derives a
// status, never mints provenance, and shows every saved item's age from its
// canonical `saved_at`, recomputed on a tick so an age never freezes.
//
// What the page can do, each through one server door:
// - create / rename / delete a folder;
// - add an item by hand (always saved as a human — the server stamps it);
// - remove an item;
// - pin the folder on Home (a `knowledge-folder` composition widget);
// - "Create goal from folder": opens the brief interview seeded by the
//   folder. No Goal exists until that interview commits; the folder is
//   linked to the Goal on commit, and the link shows up here afterwards.
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, apiDelete, apiGet, apiPatch, apiPost } from "../lib/api";
import { useWorkspaces } from "../context/WorkspaceContext";
import { useUser } from "../App";
import type {
  KnowledgeFolder,
  KnowledgeFolderSummary,
  KnowledgeGoalLink,
  KnowledgeItem,
  KnowledgeItemKind,
  StartGoalResult,
} from "../lib/knowledge";
import {
  KNOWLEDGE_ITEM_KINDS,
  folderGoalsPath,
  folderItemPath,
  folderItemsPath,
  folderPath,
  foldersPath,
  safeHref,
  savedAge,
  startGoalPath,
} from "../lib/knowledge";
import { addRegionPath } from "../lib/composition";
import type { HomeLayout } from "../lib/home";
import { layoutPath } from "../lib/home";
import { Card, ConfirmDialog, EmptyState, LoadingSpinner, PageHeader } from "../components/shared";

const small = { fontFamily: "var(--font-mono, var(--mono))", fontSize: 12 } as const;
const meta = { fontSize: "var(--text-machine, 12px)", color: "var(--meta, var(--pencil))" } as const;

function errorText(e: unknown, fallback: string): string {
  return e instanceof ApiError ? e.message : fallback;
}

function SaverBadge({ item }: { item: KnowledgeItem }) {
  const agent = item.saved_by_kind === "agent";
  return (
    <span
      data-testid="knowledge-saver"
      style={{
        ...small,
        padding: "1px 8px",
        borderRadius: "var(--radius-pill, 9999px)",
        color: agent ? "var(--actor-agent)" : "var(--actor-human)",
        background: agent ? "var(--actor-agent-soft)" : "var(--actor-human-soft)",
      }}
    >
      {agent ? `agent for ${item.saved_by}` : item.saved_by}
    </span>
  );
}

function ItemRow({
  item,
  now,
  canWrite,
  busy,
  onRemove,
}: {
  item: KnowledgeItem;
  now: number;
  canWrite: boolean;
  busy: boolean;
  onRemove: () => void;
}) {
  const href = safeHref(item.url);
  return (
    <li
      data-testid="knowledge-item"
      style={{ borderTop: "1px solid var(--hair, var(--line))", padding: "10px 0", display: "grid", gap: 4 }}
    >
      <div style={{ display: "flex", gap: 8, alignItems: "baseline", flexWrap: "wrap" }}>
        <span style={{ ...small, color: "var(--muted, var(--pencil))" }}>{item.kind}</span>
        {href ? (
          <a href={href} target="_blank" rel="noopener noreferrer nofollow" style={{ fontSize: 15 }}>
            {item.title}
          </a>
        ) : (
          <span style={{ fontSize: 15 }}>{item.title}</span>
        )}
        {canWrite && (
          <button
            type="button"
            style={{ ...small, marginLeft: "auto" }}
            disabled={busy}
            aria-label={`Remove ${item.title}`}
            onClick={onRemove}
          >
            Remove
          </button>
        )}
      </div>
      {item.snippet && (
        <p style={{ margin: 0, fontSize: 13, whiteSpace: "pre-wrap", color: "var(--fg-2, inherit)" }}>
          {item.snippet}
        </p>
      )}
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", ...meta }}>
        <SaverBadge item={item} />
        <span title={item.saved_at} style={{ color: "var(--age-fresh)" }}>
          saved {savedAge(item.saved_at, now)}
        </span>
        {item.source_session_id && <span>from chat {item.source_session_id}</span>}
        {item.source_run_id && <span>from run {item.source_run_id}</span>}
      </div>
    </li>
  );
}

function AddItemForm({ onSave, busy }: { onSave: (body: Record<string, unknown>) => void; busy: boolean }) {
  const [kind, setKind] = useState<KnowledgeItemKind>("link");
  const [title, setTitle] = useState("");
  const [url, setUrl] = useState("");
  const [snippet, setSnippet] = useState("");
  return (
    <form
      aria-label="Add an item"
      style={{ display: "grid", gap: 6, marginTop: 12 }}
      onSubmit={(e) => {
        e.preventDefault();
        if (!title.trim()) return;
        onSave({ kind, title: title.trim(), url: url.trim() || null, snippet });
        setTitle("");
        setUrl("");
        setSnippet("");
      }}
    >
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap" }}>
        <label htmlFor="know-item-kind" style={small}>
          Kind{" "}
          <select
            id="know-item-kind"
            value={kind}
            onChange={(e) => setKind(e.target.value as KnowledgeItemKind)}
          >
            {KNOWLEDGE_ITEM_KINDS.map((k) => (
              <option key={k} value={k}>
                {k}
              </option>
            ))}
          </select>
        </label>
        <input
          aria-label="Item title"
          placeholder="Title"
          maxLength={300}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          style={{ flex: "1 1 200px" }}
        />
        <input
          aria-label="Item link"
          placeholder="https://…"
          maxLength={2048}
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          style={{ flex: "1 1 200px" }}
        />
      </div>
      <textarea
        aria-label="Item snippet"
        placeholder="Snippet or note (optional)"
        maxLength={4000}
        rows={2}
        value={snippet}
        onChange={(e) => setSnippet(e.target.value)}
      />
      <div>
        <button type="submit" style={small} disabled={busy || !title.trim()}>
          Save item
        </button>
      </div>
    </form>
  );
}

export default function Know() {
  const { activeWorkspaceId, activeWorkspace } = useWorkspaces();
  const [params, setParams] = useSearchParams();
  const selectedId = params.get("folder");
  const [folders, setFolders] = useState<KnowledgeFolderSummary[] | null>(null);
  const [folder, setFolder] = useState<KnowledgeFolder | null>(null);
  const [links, setLinks] = useState<KnowledgeGoalLink[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [newName, setNewName] = useState("");
  const [renaming, setRenaming] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [now, setNow] = useState(() => Date.now());

  const user = useUser();
  const myRole = useMemo(
    () => (activeWorkspace?.members ?? []).find((m) => m.user_id === user?.id)?.role,
    [activeWorkspace, user],
  );
  // The server re-checks the viewer line on every write; this only hides
  // controls a viewer could never use. Unknown role keeps the controls.
  const canWrite = myRole !== "viewer";

  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(id);
  }, []);

  const loadFolders = useCallback(async () => {
    if (!activeWorkspaceId) return;
    try {
      const body = await apiGet<{ folders: KnowledgeFolderSummary[] }>(foldersPath(activeWorkspaceId));
      setFolders(body.folders);
      setError(null);
    } catch (e) {
      setFolders([]);
      setError(errorText(e, "Couldn't load knowledge folders."));
    }
  }, [activeWorkspaceId]);

  const loadFolder = useCallback(async () => {
    if (!activeWorkspaceId || !selectedId) {
      setFolder(null);
      setLinks([]);
      return;
    }
    try {
      const [detail, goalLinks] = await Promise.all([
        apiGet<KnowledgeFolder>(folderPath(activeWorkspaceId, selectedId)),
        apiGet<{ links: KnowledgeGoalLink[] }>(folderGoalsPath(activeWorkspaceId, selectedId)),
      ]);
      setFolder(detail);
      setLinks(goalLinks.links);
    } catch (e) {
      setFolder(null);
      setLinks([]);
      setError(errorText(e, "Couldn't load this folder."));
    }
  }, [activeWorkspaceId, selectedId]);

  // Loads are deferred to a timer tick rather than run in the effect body (a
  // synchronous load cascades a render on mount — same pattern as Goals).
  useEffect(() => {
    const first = setTimeout(() => void loadFolders(), 0);
    return () => clearTimeout(first);
  }, [loadFolders]);
  useEffect(() => {
    const first = setTimeout(() => void loadFolder(), 0);
    return () => clearTimeout(first);
  }, [loadFolder]);

  const act = async (label: string, run: () => Promise<unknown>, after?: () => void) => {
    setBusy(true);
    setNotice(null);
    try {
      await run();
      setError(null);
      after?.();
      await Promise.all([loadFolders(), loadFolder()]);
    } catch (e) {
      setError(errorText(e, `Couldn't ${label}. Nothing was changed.`));
    } finally {
      setBusy(false);
    }
  };

  const select = (id: string | null) => {
    const next = new URLSearchParams(params);
    if (id) next.set("folder", id);
    else next.delete("folder");
    setParams(next, { replace: true });
  };

  if (!activeWorkspaceId) {
    return (
      <div style={{ padding: 16 }}>
        <PageHeader title="Know" subtitle="Knowledge folders" />
        <EmptyState title="No Workspace selected" />
      </div>
    );
  }
  const ws = activeWorkspaceId;

  const pinOnHome = (f: KnowledgeFolder) =>
    act("pin the folder on Home", async () => {
      const layout = await apiGet<HomeLayout>(layoutPath(ws));
      await apiPost(addRegionPath({ host: "home", workspaceId: ws }), {
        module: "knowledge-folder",
        resourceType: "knowledge_folder",
        resourceId: f.id,
        pinned: true,
        expectedRevision: layout.revision,
      });
    }, () => setNotice(`Pinned "${f.name}" on Home.`));

  const startGoal = (f: KnowledgeFolder) =>
    act("open a brief from this folder", async () => {
      const result = await apiPost<StartGoalResult>(startGoalPath(ws, f.id));
      setNotice(
        `${result.text} — Answer in the Workspace Agent. No Goal exists until you commit the brief; this folder will be linked to it then.`,
      );
    });

  return (
    <div style={{ padding: 16 }} data-testid="know-page">
      <PageHeader
        title="Know"
        subtitle="Knowledge folders: saved sources with where they came from and who saved them."
      />
      {error && (
        <p
          role="alert"
          style={{
            background: "var(--face-error-bg)",
            color: "var(--face-error-fg)",
            border: "1px solid var(--face-error-border)",
            borderRadius: "var(--radius-sm, 8px)",
            padding: "8px 12px",
          }}
        >
          {error}
        </p>
      )}
      {notice && (
        <p role="status" style={{ padding: "8px 12px", background: "var(--well)", borderRadius: "var(--radius-sm, 8px)" }}>
          {notice}
        </p>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "minmax(220px, 1fr) 3fr", gap: 16 }}>
        <Card>
          <h2 style={{ margin: "0 0 8px", fontSize: 16 }}>Folders</h2>
          {folders === null && <LoadingSpinner />}
          {folders?.length === 0 && <p style={meta}>No folders yet.</p>}
          <ul style={{ listStyle: "none", margin: 0, padding: 0, display: "grid", gap: 4 }} data-testid="knowledge-folders">
            {(folders ?? []).map((f) => (
              <li key={f.id}>
                <button
                  type="button"
                  aria-current={f.id === selectedId ? "true" : undefined}
                  onClick={() => select(f.id)}
                  style={{
                    width: "100%",
                    textAlign: "left",
                    padding: "6px 8px",
                    border: "1px solid var(--hair, var(--line))",
                    background: f.id === selectedId ? "var(--accent-soft)" : "transparent",
                    cursor: "pointer",
                  }}
                >
                  {f.name}
                  <span style={{ ...meta, display: "block" }}>
                    {f.item_count} item{f.item_count === 1 ? "" : "s"} · updated {savedAge(f.updated_at, now)}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {canWrite && (
            <form
              aria-label="New folder"
              style={{ display: "flex", gap: 6, marginTop: 10 }}
              onSubmit={(e) => {
                e.preventDefault();
                const name = newName.trim();
                if (!name) return;
                void act(
                  "create the folder",
                  async () => {
                    const created = await apiPost<KnowledgeFolder>(foldersPath(ws), { name });
                    select(created.id);
                  },
                  () => setNewName(""),
                );
              }}
            >
              <input
                aria-label="New folder name"
                placeholder="New folder"
                maxLength={120}
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                style={{ flex: 1, minWidth: 0 }}
              />
              <button type="submit" style={small} disabled={busy || !newName.trim()}>
                Create
              </button>
            </form>
          )}
        </Card>

        <Card>
          {!selectedId && <p style={meta}>Pick a folder to see what it holds.</p>}
          {selectedId && !folder && !error && <LoadingSpinner />}
          {folder && (
            <div data-testid="knowledge-folder-detail">
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                {renaming !== null ? (
                  <form
                    aria-label="Rename folder"
                    style={{ display: "flex", gap: 6 }}
                    onSubmit={(e) => {
                      e.preventDefault();
                      const name = renaming.trim();
                      if (!name) return;
                      void act(
                        "rename the folder",
                        () => apiPatch(folderPath(ws, folder.id), { name }),
                        () => setRenaming(null),
                      );
                    }}
                  >
                    <input
                      aria-label="Folder name"
                      maxLength={120}
                      value={renaming}
                      onChange={(e) => setRenaming(e.target.value)}
                    />
                    <button type="submit" style={small} disabled={busy}>
                      Save
                    </button>
                    <button type="button" style={small} onClick={() => setRenaming(null)}>
                      Cancel
                    </button>
                  </form>
                ) : (
                  <h2 style={{ margin: 0, fontSize: 18 }}>{folder.name}</h2>
                )}
                {folder.project_id && <span style={meta}>project {folder.project_id}</span>}
                {canWrite && renaming === null && (
                  <div style={{ display: "flex", gap: 4, marginLeft: "auto", flexWrap: "wrap" }}>
                    <button type="button" style={small} disabled={busy} onClick={() => setRenaming(folder.name)}>
                      Rename
                    </button>
                    <button type="button" style={small} disabled={busy} onClick={() => void pinOnHome(folder)}>
                      Pin on Home
                    </button>
                    <button type="button" style={small} disabled={busy} onClick={() => void startGoal(folder)}>
                      Create goal from folder
                    </button>
                    <button type="button" style={small} disabled={busy} onClick={() => setConfirmDelete(true)}>
                      Delete
                    </button>
                  </div>
                )}
              </div>
              <p style={{ ...meta, margin: "4px 0 0" }}>
                Created by {folder.created_by} · {savedAge(folder.created_at, now)}
              </p>

              {links.length > 0 && (
                <div style={{ marginTop: 10 }} data-testid="knowledge-goal-links">
                  <span style={meta}>Linked goals:</span>{" "}
                  {links.map((link) => (
                    <span key={link.goal_id} style={{ ...small, marginRight: 8 }}>
                      <Link to={`/goals?ws=${encodeURIComponent(ws)}&goal=${encodeURIComponent(link.goal_id)}`}>
                        {link.goal_id}
                      </Link>
                      {canWrite && (
                        <button
                          type="button"
                          style={{ ...small, marginLeft: 4 }}
                          disabled={busy}
                          aria-label={`Unlink goal ${link.goal_id}`}
                          onClick={() =>
                            void act("unlink the goal", () =>
                              apiDelete(`${folderGoalsPath(ws, folder.id)}/${encodeURIComponent(link.goal_id)}`),
                            )
                          }
                        >
                          ×
                        </button>
                      )}
                    </span>
                  ))}
                </div>
              )}

              {folder.items.length === 0 ? (
                <p style={{ ...meta, marginTop: 12 }}>
                  Nothing saved here yet. Add a source below, or use "Save to folder" under a Workspace Agent reply.
                </p>
              ) : (
                <ul style={{ listStyle: "none", margin: "12px 0 0", padding: 0 }}>
                  {[...folder.items].reverse().map((item) => (
                    <ItemRow
                      key={item.id}
                      item={item}
                      now={now}
                      canWrite={canWrite}
                      busy={busy}
                      onRemove={() =>
                        void act("remove the item", () => apiDelete(folderItemPath(ws, folder.id, item.id)))
                      }
                    />
                  ))}
                </ul>
              )}
              {canWrite && (
                <AddItemForm
                  busy={busy}
                  onSave={(body) =>
                    void act("save the item", () => apiPost(folderItemsPath(ws, folder.id), body))
                  }
                />
              )}
              <ConfirmDialog
                open={confirmDelete}
                onClose={() => setConfirmDelete(false)}
                onConfirm={() => {
                  setConfirmDelete(false);
                  void act("delete the folder", () => apiDelete(folderPath(ws, folder.id)), () => select(null));
                }}
                title="Delete folder"
                message={`Delete "${folder.name}" and its ${folder.items.length} saved item(s)? Goal links to it are removed too. This cannot be undone.`}
              />
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
