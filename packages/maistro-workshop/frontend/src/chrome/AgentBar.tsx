import type { BarAction, BarMessage } from "../state/types";

type Props = {
  readonly message: BarMessage | null;
  readonly undoLabel: string | null;
  readonly onAction: (action: BarAction) => void;
  readonly onUndo: () => void;
  readonly contextPct: number;
  readonly pathLabel: string;
};

export function AgentBar({
  message,
  undoLabel,
  onAction,
  onUndo,
  contextPct,
  pathLabel,
}: Props) {
  return (
    <footer className="agent-bar">
      {message ? (
        <div className={`bar-notice actor-${message.actor.toLowerCase()}`}>
          <div>
            <div className="actor">{message.actor}</div>
            <p>{message.text}</p>
            {message.actions && message.actions.length > 0 ? (
              <div className="choices">
                {message.actions.map((a) => (
                  <button
                    key={a.id}
                    type="button"
                    className={`btn${a.kind === "primary" ? " pri" : ""}${a.kind === "danger" ? " warn" : ""}`}
                    onClick={() => onAction(a)}
                  >
                    {a.label}
                  </button>
                ))}
              </div>
            ) : null}
          </div>
          {undoLabel ? (
            <button type="button" className="btn" onClick={onUndo}>
              Undo
            </button>
          ) : null}
        </div>
      ) : undoLabel ? (
        <div className="bar-notice actor-system">
          <div>
            <div className="actor">System</div>
            <p>
              {undoLabel} · Undo
            </p>
          </div>
          <button type="button" className="btn" onClick={onUndo}>
            Undo
          </button>
        </div>
      ) : null}
      <div className="composer-in">
        <button type="button" className="btn">
          Talk
        </button>
        <input placeholder="Ask the Agent…" aria-label="Ask the Agent" />
        <button type="button" className="btn pri">
          Send
        </button>
      </div>
      <div className="ctx">
        <span>{pathLabel}</span>
        <span>Context {contextPct}%</span>
      </div>
    </footer>
  );
}
