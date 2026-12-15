// Wait-age line for Decide rows: "waiting 2h · due in 20m". Renders only the
// canonical stamps it is handed (see lib/waitAge.ts); the parent owns the
// clock so one timer drives every row on a page.

import type { CSSProperties } from "react";
import { dueStateOf, waitAgeOf } from "../lib/waitAge";

const LINE_STYLE: CSSProperties = {
  display: "inline-flex",
  flexWrap: "wrap",
  gap: 8,
  alignItems: "baseline",
  fontFamily: "var(--mono)",
  fontSize: 12,
  // Digits keep one width so a ticking label never shifts its neighbours.
  fontVariantNumeric: "tabular-nums",
  whiteSpace: "nowrap",
};

/** Room for the longest label ("waiting 23h 59m" / "expires in 9h 59m"). */
const SLOT_STYLE: CSSProperties = { display: "inline-block", minWidth: "17ch" };

export function WaitAge({
  since,
  deadline,
  deadlineKind = "due",
  now,
  staleAfterMs,
  testId,
}: {
  /** Canonical start of the wait (e.g. a pause's `paused_at`). */
  since: string | null | undefined;
  /** Canonical deadline/expiry, when the source persists one. */
  deadline?: string | null;
  deadlineKind?: "due" | "expires";
  now: number;
  staleAfterMs: number;
  testId?: string;
}) {
  const age = waitAgeOf(since, now, staleAfterMs);
  const due = dueStateOf(deadline, now, deadlineKind);
  return (
    <span style={LINE_STYLE} data-testid={testId}>
      {age ? (
        <time
          dateTime={age.since}
          title={`Waiting since ${age.since}`}
          data-stale={age.stale ? "true" : "false"}
          style={{
            ...SLOT_STYLE,
            color: age.stale ? "var(--age-stale)" : "var(--age-fresh)",
          }}
        >
          {age.label}
        </time>
      ) : (
        // The source recorded no start time: say so instead of guessing one.
        <span style={{ ...SLOT_STYLE, color: "var(--age-fresh)" }}>age not recorded</span>
      )}
      {due ? (
        <time
          dateTime={due.at}
          title={`${deadlineKind === "due" ? "Deadline" : "Expires"} ${due.at}`}
          data-missed={due.missed ? "true" : "false"}
          style={{
            ...SLOT_STYLE,
            color: due.missed ? "var(--age-stale)" : "var(--age-fresh)",
            fontWeight: due.missed ? 600 : undefined,
          }}
        >
          {due.label}
        </time>
      ) : null}
    </span>
  );
}
