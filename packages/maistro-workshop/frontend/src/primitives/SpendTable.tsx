import type { SpendRow } from "./types";

type Props = {
  readonly label: string;
  readonly rows: readonly SpendRow[];
};

function formatCents(cents: number): string {
  return `$${(cents / 100).toFixed(2)}`;
}

export function SpendTable({ label, rows }: Props) {
  const total = rows.reduce((sum, row) => sum + row.amountCents, 0);
  return (
    <div className="primitive-spend" aria-label={label}>
      <span>{label}</span>
      <div className="spend-scroll">
        {rows.length === 0 ? (
          <p className="hint">No spend yet.</p>
        ) : (
          rows.map((row) => (
            <div key={row.id} className="spend-row">
              <span>{row.label}</span>
              <span>{formatCents(row.amountCents)}</span>
            </div>
          ))
        )}
      </div>
      <div className="spend-row total">
        <b>Total</b>
        <b>{formatCents(total)}</b>
      </div>
    </div>
  );
}
