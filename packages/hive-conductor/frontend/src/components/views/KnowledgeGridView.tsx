/** View Template 6 — Knowledge Grid (`Know` default view: list/grid, NEVER a board). */

import { useMemo, useState, type FormEvent } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import type { WorkshopDataState } from "../../hooks/useWorkshopData";
import { useToast } from "../shared";
import {
  ActorBadge,
  AssistWalkthroughTip,
  OriginStamp,
  TierBadge,
  WaitAge,
} from "./PresentationPrimitives";

export function KnowledgeGridView({
  data,
  assist,
}: {
  data: WorkshopDataState;
  assist: AssistPreferences;
}) {
  const toast = useToast();
  const [selectedNs, setSelectedNs] = useState<string>("all");
  const [title, setTitle] = useState("");
  const [body, setBody] = useState("");
  const [busy, setBusy] = useState(false);

  const namespaces = useMemo(() => {
    const set = new Set<string>();
    for (const m of data.memories) set.add(m.namespace || "general");
    return ["all", ...Array.from(set).sort()];
  }, [data.memories]);

  const filtered = useMemo(() => {
    if (selectedNs === "all") return data.memories;
    return data.memories.filter((m) => (m.namespace || "general") === selectedNs);
  }, [data.memories, selectedNs]);

  async function handleAddNote(e: FormEvent) {
    e.preventDefault();
    if (!title.trim() && !body.trim()) return;
    setBusy(true);
    try {
      await data.createMemoryEntry(title, body, selectedNs === "all" ? "research" : selectedNs);
      setTitle("");
      setBody("");
      toast("Saved entry to Knowledge store", "ok");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Couldn't save knowledge entry", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "var(--ws-gap)" }} data-testid="view-knowledge-grid">
      <AssistWalkthroughTip
        assist={assist}
        title="How Notes & Research works"
        body="Keep reference notes, sources, and research findings here. Know stays a calm grid or list — never a status board."
      />

      <form
        onSubmit={(e) => void handleAddNote(e)}
        className="ws-card"
        aria-label="Add knowledge entry"
      >
        <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
          <input
            id="ws-know-title"
            aria-label="Note title"
            className="ws-input"
            style={{ flex: "1 1 200px" }}
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder={assistText("Reference title…", "Short title for this note…", assist)}
          />
          <input
            id="ws-know-body"
            aria-label="Note detail"
            className="ws-input"
            style={{ flex: "2 1 280px" }}
            value={body}
            onChange={(e) => setBody(e.target.value)}
            placeholder={assistText("Source summary or finding…", "What you want to remember…", assist)}
          />
          <button type="submit" className="ws-btn ws-btn-primary" disabled={busy || (!title.trim() && !body.trim())}>
            {assistText("Save to Know", "Save note", assist)}
          </button>
        </div>
      </form>

      {namespaces.length > 1 && (
        <div className="ws-meta-row" role="tablist" aria-label="Knowledge namespaces">
          {namespaces.map((ns) => (
            <button
              key={ns}
              type="button"
              role="tab"
              aria-selected={selectedNs === ns}
              className={`ws-btn${selectedNs === ns ? " ws-btn-primary" : ""}`}
              onClick={() => setSelectedNs(ns)}
            >
              {ns === "all" ? `All (${data.memories.length})` : ns}
            </button>
          ))}
        </div>
      )}

      {filtered.length === 0 ? (
        <div className="ws-card">
          <h3 style={{ margin: 0, fontSize: 18 }}>Nothing saved in Know yet</h3>
          <p style={{ margin: 0, color: "var(--muted)" }}>
            Add a research note or reference above. Every entry is stored in the canonical memory service with provenance.
          </p>
        </div>
      ) : (
        <div className="ws-know-grid">
          {filtered.map((entry) => (
            <article key={entry.id} className="ws-card" data-testid={`know-card-${entry.id}`}>
              <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                <span className="ws-river-date-pill">{entry.namespace || "general"}</span>
                <OriginStamp origin="pinned" assist={assist} />
              </div>
              <h4 style={{ margin: 0, fontSize: 17, overflowWrap: "anywhere" }}>{entry.key}</h4>
              <p style={{ margin: 0, color: "var(--fg-2)", overflowWrap: "anywhere" }}>{entry.value}</p>
              <div className="ws-meta-row" style={{ marginTop: "auto" }}>
                <ActorBadge actor="you" assist={assist} />
                <TierBadge tier="acts_alone" assist={assist} />
                <WaitAge sinceIso={entry.updated_at ?? entry.created_at ?? null} />
              </div>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
