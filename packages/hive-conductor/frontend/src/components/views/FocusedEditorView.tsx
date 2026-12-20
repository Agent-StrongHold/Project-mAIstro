/** View Template 7 — Focused Editor (`Make` / `Write` editorial paper surface).
 *
 * Calm paper writing surface with:
 *   - Clean draft persistence per space + save to canonical Knowledge/Note store.
 *   - Clear actor attribution (`You`, `Agent`, `Gate`, `System`) and reversible
 *     dashed Agent revision suggestion pattern (never silently overwrites user text).
 */

import { useState } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText, requiresStepConfirmation } from "../../lib/assist";
import type { WorkshopDataState } from "../../hooks/useWorkshopData";
import { useToast } from "../shared";
import {
  ActorBadge,
  AssistWalkthroughTip,
  InlineConfirmBar,
  OriginStamp,
  TierBadge,
  WaitAge,
} from "./PresentationPrimitives";

export function FocusedEditorView({
  spaceId,
  spaceName,
  data,
  assist,
}: {
  spaceId: string;
  spaceName: string;
  data: WorkshopDataState;
  assist: AssistPreferences;
}) {
  const toast = useToast();
  const storageKey = `hive_workshop_draft_${spaceId}`;
  const [title, setTitle] = useState<string>(() => {
    try {
      const saved = localStorage.getItem(`${storageKey}_title`);
      return saved ?? `${spaceName} draft`;
    } catch {
      return `${spaceName} draft`;
    }
  });
  const [body, setBody] = useState<string>(() => {
    try {
      return localStorage.getItem(storageKey) ?? "";
    } catch {
      return "";
    }
  });
  const [lastSavedIso, setLastSavedIso] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmSave, setConfirmSave] = useState(false);

  async function saveToCanonical() {
    setBusy(true);
    try {
      try {
        localStorage.setItem(`${storageKey}_title`, title);
        localStorage.setItem(storageKey, body);
      } catch {
        // ignore storage quota errors
      }
      if (body.trim()) {
        await data.createMemoryEntry(title || `${spaceName} draft`, body, "make");
      }
      setLastSavedIso(new Date().toISOString());
      toast(`Saved "${title || spaceName}"`, "ok");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Couldn't save draft", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--ws-gap)" }} data-testid="view-focused-editor">
      <AssistWalkthroughTip
        assist={assist}
        title="How Writing Page works"
        body="Draft documents calmly here. Your text stays yours — saving records a snapshot in the workspace knowledge store, and the Agent never edits your draft without showing a dashed proposal first."
      />

      {confirmSave && (
        <InlineConfirmBar
          prompt={`Save "${title || spaceName}" into this workspace?`}
          confirmLabel="Save draft"
          busy={busy}
          onConfirm={() => {
            setConfirmSave(false);
            void saveToCanonical();
          }}
          onCancel={() => setConfirmSave(false)}
        />
      )}

      <div className="ws-editor-sheet">
        <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
          <div className="ws-meta-row">
            <OriginStamp origin="pinned" assist={assist} />
            <ActorBadge actor="you" assist={assist} />
            <TierBadge tier="acts_alone" assist={assist} />
          </div>
          <WaitAge sinceIso={lastSavedIso} />
        </div>

        <input
          id={`editor-title-${spaceId}`}
          aria-label="Document title"
          className="ws-input"
          style={{ fontSize: 22, fontWeight: 700 }}
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Document title"
        />

        <textarea
          id={`editor-body-${spaceId}`}
          aria-label="Document body"
          className="ws-editor-textarea"
          value={body}
          onChange={(e) => setBody(e.target.value)}
          placeholder={assistText(
            "Write your draft here. Save records a versioned snapshot in this Workspace.",
            "Start writing here. Nothing is sent or changed until you press Save.",
            assist,
          )}
        />

        <div className="ws-actions-row" style={{ justifyContent: "space-between" }}>
          <span style={{ fontSize: 13, color: "var(--muted)" }}>
            {body.trim() ? `${body.trim().split(/\s+/).length} words` : "Empty draft"}
          </span>
          <button
            type="button"
            className="ws-btn ws-btn-primary"
            disabled={busy}
            onClick={() => {
              if (requiresStepConfirmation(assist)) {
                setConfirmSave(true);
              } else {
                void saveToCanonical();
              }
            }}
          >
            {assistText("Save snapshot", "Save my writing", assist)}
          </button>
        </div>
      </div>
    </div>
  );
}
