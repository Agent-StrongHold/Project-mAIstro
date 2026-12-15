/** Server-computed display tier (D4) wire shapes. Under `lib/` for typed-client.
 *
 * The tier is read-only projection from `backend/services/action_tier.py`:
 * the UI renders exactly what the server computed and never derives a tier
 * from item fields, ages, or anything an agent wrote.
 */

export type DisplayTierName = "acts_alone" | "needs_approval" | "urgent";

export type DisplayTierInputs = {
  policy_decision: string;
  decision_source: string;
  reversibility: string | null;
  reversibility_source: string | null;
  deadline: string | null;
  deadline_source: string | null;
  approval_window_seconds: number | null;
  urgent_threshold_seconds: number;
};

export type DisplayTier = {
  tier: DisplayTierName;
  inputs: DisplayTierInputs;
  reasons: string[];
};

export type TierSummary = {
  counts_by_tier: Partial<Record<DisplayTierName, number>>;
};

const TIER_LABELS: Record<DisplayTierName, string> = {
  acts_alone: "Acts alone",
  needs_approval: "Needs approval",
  urgent: "Urgent",
};

export function tierLabel(name: string): string {
  return TIER_LABELS[name as DisplayTierName] ?? name;
}

/** Ordered, labelled rows for the "why this tier" disclosure (nulls omitted). */
export function tierInputRows(inputs: DisplayTierInputs): Array<[string, string]> {
  const rows: Array<[string, string | number | null]> = [
    ["Policy decision", inputs.policy_decision],
    ["Decided by", inputs.decision_source],
    ["Reversibility", inputs.reversibility],
    ["Reversibility from", inputs.reversibility_source],
    ["Deadline", inputs.deadline],
    ["Deadline from", inputs.deadline_source],
    ["Approval window (s)", inputs.approval_window_seconds],
    ["Urgent within (s)", inputs.urgent_threshold_seconds],
  ];
  return rows
    .filter((row): row is [string, string | number] => row[1] !== null && row[1] !== "")
    .map(([label, value]) => [label, String(value)]);
}

export function urgentCount(summary: TierSummary | null | undefined): number {
  return summary?.counts_by_tier?.urgent ?? 0;
}
