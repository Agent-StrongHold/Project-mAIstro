import type { SpendRow } from "./types";
import { EmptyAsk } from "./EmptyAsk";

type Props = {
  readonly rows: readonly SpendRow[];
  readonly onAskFill: () => void;
};

function formatCents(cents: number): string {
  return `$${(cents / 100).toFixed(2)}`;
}

export function SpendTable({ rows, onAskFill }: Props) {
  if (rows.length === 0) {
    return <EmptyAsk onAsk={onAskFill} />;
  }
  const total = rows.reduce((sum, row) => sum + row.amountCents, 0);
  return (
    <div className="primitive-spend">
      {rows.map((row) => (
        <div key={row.id} className="spend-row">
          <span>{row.label}</span>
          <span>{formatCents(row.amountCents)}</span>
        </div>
      ))}
      <div className="spend-row total">
        <b>Total</b>
        <b>{formatCents(total)}</b>
      </div>
    </div>
  );
}
