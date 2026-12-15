// "Save to folder" (D2): a small, self-contained control that saves one piece
// of agent output into a knowledge folder through the canonical route. The
// server stamps who saved it (this door always saves as the human) and scans
// the text before storing; this control only chooses the folder and sends
// the snippet with the chat session it came from.
import { useState } from "react";
import { ApiError, apiGet, apiPost } from "../lib/api";
import type { KnowledgeFolderSummary, KnowledgeItemInput } from "../lib/knowledge";
import { folderItemsPath, foldersPath } from "../lib/knowledge";

const small = { fontFamily: "var(--font-mono, var(--mono))", fontSize: 12 } as const;

function titleFrom(text: string): string {
  const firstLine = text.trim().split("\n")[0] ?? "";
  return firstLine.length > 80 ? `${firstLine.slice(0, 79)}…` : firstLine || "Saved snippet";
}

export function SaveToFolder({
  workspaceId,
  text,
  sessionId,
}: {
  workspaceId: string;
  text: string;
  sessionId?: string | null;
}) {
  const [open, setOpen] = useState(false);
  const [folders, setFolders] = useState<KnowledgeFolderSummary[] | null>(null);
  const [folderId, setFolderId] = useState("");
  const [state, setState] = useState<"idle" | "saving" | "saved" | "error">("idle");
  const [message, setMessage] = useState<string | null>(null);

  const openPicker = async () => {
    setOpen(true);
    setMessage(null);
    if (folders !== null) return;
    try {
      const body = await apiGet<{ folders: KnowledgeFolderSummary[] }>(foldersPath(workspaceId));
      setFolders(body.folders);
      setFolderId(body.folders[0]?.id ?? "");
    } catch (e) {
      setFolders([]);
      setMessage(e instanceof ApiError ? e.message : "Couldn't load folders.");
    }
  };

  const save = async () => {
    if (!folderId) return;
    setState("saving");
    const body: KnowledgeItemInput = {
      kind: "snippet",
      title: titleFrom(text),
      snippet: text.slice(0, 4000),
      source_session_id: sessionId ?? null,
    };
    try {
      await apiPost(folderItemsPath(workspaceId, folderId), body);
      setState("saved");
      setOpen(false);
      setMessage("Saved to folder.");
    } catch (e) {
      setState("error");
      setMessage(e instanceof ApiError ? e.message : "Couldn't save. Nothing was stored.");
    }
  };

  return (
    <div className="save-to-folder" style={{ marginTop: 4, display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
      {!open && (
        <button
          type="button"
          style={small}
          aria-label="Save this reply to a knowledge folder"
          disabled={state === "saving"}
          onClick={() => void openPicker()}
        >
          Save to folder
        </button>
      )}
      {open && (
        <>
          {folders === null ? (
            <span style={small}>Loading folders…</span>
          ) : folders.length === 0 ? (
            <span style={small}>No folders yet — create one on the Know page.</span>
          ) : (
            <select
              aria-label="Knowledge folder"
              style={small}
              value={folderId}
              onChange={(e) => setFolderId(e.target.value)}
            >
              {folders.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.name}
                </option>
              ))}
            </select>
          )}
          <button
            type="button"
            style={small}
            disabled={!folderId || state === "saving"}
            onClick={() => void save()}
          >
            Save
          </button>
          <button type="button" style={small} onClick={() => setOpen(false)}>
            Cancel
          </button>
        </>
      )}
      {message && (
        <span role="status" style={{ ...small, color: state === "error" ? "var(--warn)" : "var(--muted, var(--pencil))" }}>
          {message}
        </span>
      )}
    </div>
  );
}
