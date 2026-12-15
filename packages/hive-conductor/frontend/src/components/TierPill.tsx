// Display-tier pill (D4) with a "why this tier" disclosure. Renders only the
// server-computed tier and the inputs the server says produced it; an item the
// server gave no tier (not an action) renders nothing rather than a guess.

import type { DisplayTier, DisplayTierName } from "../lib/actionTier";
import { tierInputRows, tierLabel } from "../lib/actionTier";

const TIER_COLORS: Record<DisplayTierName, { fg: string; bg: string }> = {
  acts_alone: { fg: "var(--success)", bg: "var(--success-soft)" },
  needs_approval: { fg: "var(--warn)", bg: "var(--warn-soft)" },
  urgent: { fg: "var(--danger)", bg: "var(--danger-soft)" },
};

export function TierPill({ tier }: { tier: DisplayTier | null | undefined }) {
  if (!tier) return null;
  const colors = TIER_COLORS[tier.tier] ?? { fg: "var(--muted)", bg: "transparent" };
  const rows = tierInputRows(tier.inputs);
  return (
    <details
      data-testid="tier-pill"
      data-tier={tier.tier}
      style={{ display: "inline-block", fontSize: 12 }}
    >
      <summary
        style={{
          display: "inline-block",
          cursor: "pointer",
          listStyle: "none",
          padding: "1px 8px",
          borderRadius: "var(--radius-pill, 9999px)",
          color: colors.fg,
          background: colors.bg,
          border: `1px solid ${colors.fg}`,
          fontWeight: 600,
        }}
        aria-label={`${tierLabel(tier.tier)} — show why`}
      >
        {tierLabel(tier.tier)}
      </summary>
      <div
        data-testid="tier-why"
        style={{
          marginTop: 4,
          padding: "6px 8px",
          border: "1px solid var(--border-soft, var(--line))",
          borderRadius: "var(--radius-sm, 4px)",
          background: "var(--surface-warm, transparent)",
          color: "var(--fg-2, inherit)",
        }}
      >
        <div style={{ fontWeight: 600, marginBottom: 4 }}>Why this tier</div>
        {tier.reasons.length > 0 ? (
          <ul style={{ margin: "0 0 4px", paddingLeft: 16 }}>
            {tier.reasons.map((reason) => (
              <li key={reason}>{reason}</li>
            ))}
          </ul>
        ) : null}
        <dl
          style={{
            margin: 0,
            display: "grid",
            gridTemplateColumns: "auto 1fr",
            columnGap: 8,
            fontFamily: "var(--mono)",
            color: "var(--meta, inherit)",
          }}
        >
          {rows.map(([label, value]) => (
            <div key={label} style={{ display: "contents" }}>
              <dt>{label}</dt>
              <dd style={{ margin: 0 }}>{value}</dd>
            </div>
          ))}
        </dl>
      </div>
    </details>
  );
}
