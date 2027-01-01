import type { ItemListRow } from "./types";
import { EmptyAsk } from "./EmptyAsk";

type Props = {
  readonly rows: readonly ItemListRow[];
  readonly onAskFill: () => void;
  readonly onSelect?: (id: string) => void;
};

export function ItemList({ rows, onAskFill, onSelect }: Props) {
  if (rows.length === 0) {
    return <EmptyAsk onAsk={onAskFill} />;
  }
  return (
    <ul className="primitive-item-list">
      {rows.map((row) => (
        <li key={row.id}>
          <button type="button" className="list-row" onClick={() => onSelect?.(row.id)}>
            <span className="list-label">{row.label}</span>
            {row.detail ? <span className="list-detail">{row.detail}</span> : null}
          </button>
        </li>
      ))}
    </ul>
  );
}
