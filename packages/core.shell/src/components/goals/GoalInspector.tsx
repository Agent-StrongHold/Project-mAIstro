import type { GoalView, RunEvidence } from "../../lib/goalInspection";
import { Card } from "../shared";

function fmtTime(ts: number | null): string {
  return typeof ts === "number" ? new Date(ts * 1000).toLocaleString() : "—";
}

function RunRow({ run, onOpen }: { run: RunEvidence; onOpen: (id: string) => void }) {
  const lineage: string[] = [];
  if (run.parent_run_id) lineage.push("started by another run");
  if (run.persona_id) lineage.push(`persona ${run.persona_id}`);
  if (run.actor_principal_id) lineage.push(`requested by ${run.actor_principal_id}`);
  return (
    <tr style={{ borderBottom: "1px solid var(--line)" }}>
      <td style={{ padding: "6px 8px", fontFamily: "var(--mono)", fontSize: 12 }}>
        <button type="button" onClick={() => onOpen(run.run_id)} title="Open this run's detail and live view">
          {run.run_id}
        </button>
      </td>
      <td style={{ padding: "6px 8px", fontFamily: "var(--mono)", fontSize: 12 }}>
        {run.status}
      </td>
      <td style={{ padding: "6px 8px", fontFamily: "var(--mono)", fontSize: 12 }}>
        {run.goal_revision}
      </td>
      <td style={{ padding: "6px 8px", fontSize: 12 }}>{fmtTime(run.started_at)}</td>
      <td style={{ padding: "6px 8px", fontSize: 12 }}>
        {lineage.length > 0 && <div>{lineage.join(" · ")}</div>}
        {(run.parent_run_id || run.parent_node_run_id || Object.keys(run.provenance).length > 0) && (
          <details>
            <summary>Recorded provenance</summary>
            {run.parent_run_id && (
              <div>
                Parent run:{" "}
                <button type="button" onClick={() => onOpen(run.parent_run_id as string)}>
                  {run.parent_run_id}
                </button>
              </div>
            )}
            {run.parent_node_run_id && <div>Parent step: {run.parent_node_run_id}</div>}
            {Object.keys(run.provenance).length > 0 && (
              <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", maxWidth: 360 }}>
                {JSON.stringify(run.provenance, null, 2)}
              </pre>
            )}
          </details>
        )}
        {!run.parent_run_id && !run.parent_node_run_id && lineage.length === 0 &&
          Object.keys(run.provenance).length === 0 && "—"}
      </td>
      <td style={{ padding: "6px 8px", fontSize: 12, color: "#c4452a", maxWidth: 260 }}>
        {run.error ? String(run.error) : ""}
      </td>
    </tr>
  );
}

/** Route-free projection of canonical Goal/Run evidence (#2555).
 * The authorized host supplies the view and resolves actions. This component
 * never fetches, owns execution state, or decides a Goal outcome from Run status.
 * Registration and persistent contextual hosts remain #2552/#2554 contracts.
 */
export function GoalRunInspector({
  view,
  onOpenRun,
}: {
  view: GoalView;
  onOpenRun: (id: string) => void;
}) {
  return (
    <Card>
      <h4 style={{ marginTop: 0 }}>Runs ({view.run_count})</h4>
      <p style={{ fontSize: 12, color: "var(--pencil)", marginTop: -4 }}>
        Each run is one execution toward this goal. Select one for its live
        detail, steps, and controls.
      </p>
      {view.runs.length === 0 ? (
        <p style={{ fontSize: 13, color: "var(--pencil)" }}>No recorded runs for this goal yet.</p>
      ) : (
        <div style={{ overflowX: "auto" }}>
          <table aria-label={`Runs for ${view.goal_id}`} style={{ width: "100%", borderCollapse: "collapse", fontSize: 13 }}>
            <thead>
              <tr style={{ textAlign: "left", color: "var(--pencil)", fontSize: 12 }}>
                <th scope="col" style={{ padding: "4px 8px" }}>Run</th>
                <th scope="col" style={{ padding: "4px 8px" }}>State</th>
                <th scope="col" style={{ padding: "4px 8px" }}>Revision</th>
                <th scope="col" style={{ padding: "4px 8px" }}>Started</th>
                <th scope="col" style={{ padding: "4px 8px" }}>Provenance</th>
                <th scope="col" style={{ padding: "4px 8px" }}>Error</th>
              </tr>
            </thead>
            <tbody>
              {view.runs.map((run) => <RunRow key={run.run_id} run={run} onOpen={onOpenRun} />)}
            </tbody>
          </table>
        </div>
      )}
    </Card>
  );
}
