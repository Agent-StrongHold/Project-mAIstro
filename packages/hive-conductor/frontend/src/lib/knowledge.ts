/** Knowledge folder wire shapes (decision D2). Mirrors the JSON returned by
 * `routes/knowledge_folders.py` (the Workspace's `knowledge/` sub-tree) and
 * `services.knowledge_folders`. The server is the authority for every field here, provenance included: `saved_by` and
 * `saved_by_kind` are stamped from the authenticated principal and the door
 * the write came through, never sent by this client. */

export type KnowledgeItemKind = "link" | "image" | "snippet" | "note" | "citation";

export const KNOWLEDGE_ITEM_KINDS: readonly KnowledgeItemKind[] = [
  "link",
  "image",
  "snippet",
  "note",
  "citation",
];

export type KnowledgeItem = {
  id: string;
  kind: KnowledgeItemKind;
  title: string;
  url: string | null;
  snippet: string;
  source_run_id: string | null;
  source_session_id: string | null;
  saved_by: string;
  saved_by_kind: "human" | "agent";
  saved_at: string;
};

export type KnowledgeFolderSummary = {
  id: string;
  workspace_id: string;
  project_id: string | null;
  name: string;
  created_by: string;
  created_at: string;
  updated_at: string;
  item_count: number;
};

export type KnowledgeFolder = Omit<KnowledgeFolderSummary, "item_count"> & {
  items: KnowledgeItem[];
};

export type KnowledgeGoalLink = {
  workspace_id: string;
  goal_id: string;
  folder_id: string;
  linked_by: string;
  linked_via: "manual" | "brief_commit";
  linked_at: string;
};

/** What a caller may say about an item; the saver is never part of it. */
export type KnowledgeItemInput = {
  kind: KnowledgeItemKind;
  title: string;
  url?: string | null;
  snippet?: string;
  source_run_id?: string | null;
  source_session_id?: string | null;
};

export type StartGoalResult = {
  folder_id: string;
  text: string;
  brief: Record<string, unknown>;
};

const enc = encodeURIComponent;

export function foldersPath(workspaceId: string): string {
  return `/v1/workspaces/${enc(workspaceId)}/knowledge/folders`;
}

export function folderPath(workspaceId: string, folderId: string): string {
  return `${foldersPath(workspaceId)}/${enc(folderId)}`;
}

export function folderItemsPath(workspaceId: string, folderId: string): string {
  return `${folderPath(workspaceId, folderId)}/items`;
}

export function folderItemPath(workspaceId: string, folderId: string, itemId: string): string {
  return `${folderItemsPath(workspaceId, folderId)}/${enc(itemId)}`;
}

export function folderGoalsPath(workspaceId: string, folderId: string): string {
  return `${folderPath(workspaceId, folderId)}/goals`;
}

export function startGoalPath(workspaceId: string, folderId: string): string {
  return `${folderPath(workspaceId, folderId)}/start-goal`;
}

/** Age of a saved item, from its canonical timestamp. Recomputed on every
 * render the page does, so a wait never shows a frozen age. */
export function savedAge(iso: string, now: number = Date.now()): string {
  const then = Date.parse(iso);
  if (Number.isNaN(then)) return "unknown age";
  const seconds = Math.max(0, Math.floor((now - then) / 1000));
  if (seconds < 60) return "just now";
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

/** Only render http(s) links; the server refuses anything else, and the
 * client does not trust that alone. */
export function safeHref(url: string | null): string | null {
  if (!url) return null;
  return /^https?:\/\//i.test(url) ? url : null;
}
