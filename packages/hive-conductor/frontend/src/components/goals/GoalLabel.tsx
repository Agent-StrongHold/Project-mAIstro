// One way to name a Goal everywhere: the recorded desired state's first line
// as the heading (full text on hover), the hex id beside it in mono as
// secondary text. No desired state recorded → the id alone, never a status
// standing in for a title. See lib/goalTitle.ts.
import { goalHeading, useGoalDesiredState } from "../../lib/goalTitle";

export function GoalLabel({
  goalId,
  desiredState,
  suffix,
  stacked = false,
}: {
  goalId: string;
  desiredState: string | null | undefined;
  /** Extra mono text after the id, e.g. "@ r3". */
  suffix?: string;
  /** List rows and cards: heading on one line, id on its own line under
   * it, and the label fills the remaining width of a flex row. */
  stacked?: boolean;
}) {
  const heading = goalHeading(desiredState);
  const outer = stacked
    ? { display: "block", flex: "1 1 auto", minWidth: 0, overflow: "hidden" }
    : { minWidth: 0 };
  const id = (
    <span
      style={{
        fontFamily: "var(--mono)",
        fontSize: 12,
        color: heading ? "var(--pencil)" : undefined,
        display: stacked && heading ? "block" : undefined,
        whiteSpace: stacked ? "nowrap" : undefined,
        overflow: "hidden",
        textOverflow: "ellipsis",
      }}
    >
      {goalId}
      {suffix ? ` ${suffix}` : ""}
    </span>
  );
  if (!heading) return <span style={outer}>{id}</span>;
  return (
    <span style={outer} title={heading.full}>
      <span
        style={{
          display: stacked ? "block" : undefined,
          whiteSpace: stacked ? "nowrap" : undefined,
          overflow: "hidden",
          textOverflow: "ellipsis",
        }}
      >
        {heading.text}
      </span>
      {stacked ? null : " "}
      {id}
    </span>
  );
}

/** A Goal named by id only (a backlog item's link, a run's goal context):
 * reads its desired state from the Workspace's Goal inspection door and
 * renders the same label. Until that answer arrives — or if the goal is not
 * visible in this Workspace — the id is shown alone. */
export function GoalRef({
  workspaceId,
  goalId,
  suffix,
}: {
  workspaceId: string | null | undefined;
  goalId: string;
  suffix?: string;
}) {
  const desiredState = useGoalDesiredState(workspaceId, goalId);
  return <GoalLabel goalId={goalId} desiredState={desiredState} suffix={suffix} />;
}
