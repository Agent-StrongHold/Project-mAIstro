// Origin pill for a backlog item (D3).
//
// Shows the server-stamped origin exactly as recorded: "you"/"human" for a
// person, "agent" for the Workspace Agent, and "origin unknown" for items
// that predate origin stamping. It never falls back to the free-text
// `source` field: that is a description anyone can edit, not who created it.
export type BacklogOrigin = {
  kind: "human" | "agent" | "unknown";
  principal_id: string | null;
  on_behalf_of: string | null;
};

const STYLES: Record<BacklogOrigin["kind"], { label: string; color: string; bg: string }> = {
  human: { label: "human", color: "var(--actor-human)", bg: "var(--actor-human-soft)" },
  agent: { label: "agent", color: "var(--actor-agent)", bg: "var(--actor-agent-soft)" },
  unknown: { label: "origin unknown", color: "var(--actor-system)", bg: "var(--actor-system-soft)" },
};

export function OriginPill({ origin }: { origin?: BacklogOrigin | null }) {
  const kind = origin?.kind ?? "unknown";
  const style = STYLES[kind] ?? STYLES.unknown;
  const title =
    kind === "agent"
      ? `Created by agent ${origin?.principal_id ?? "?"}${origin?.on_behalf_of ? ` in ${origin.on_behalf_of}'s turn` : ""}`
      : kind === "human"
        ? `Created by ${origin?.principal_id ?? "a person"}`
        : "Created before origin was recorded";
  return (
    <span
      title={title}
      style={{
        fontSize: 12,
        padding: "0 6px",
        borderRadius: 8,
        color: style.color,
        background: style.bg,
        border: kind === "agent" ? "1px dashed var(--actor-agent)" : "1px solid transparent",
      }}
    >
      {style.label}
    </span>
  );
}
