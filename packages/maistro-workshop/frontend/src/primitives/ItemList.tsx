import type { ItemListRow } from "./types";

type Props = {
  readonly label: string;
  readonly rows: readonly ItemListRow[];
  readonly onSelect?: (id: string) => void;
};

export function ItemList({ label, rows, onSelect }: Props) {
  return (
    <div className="primitive-field">
      <span id={`${label}-label`}>{label}</span>
      <ul className="primitive-item-list" aria-labelledby={`${label}-label`} aria-label={label}>
        {rows.length === 0 ? (
          <li className="hint">No rows yet.</li>
        ) : (
          rows.map((row) => (
            <li key={row.id}>
              <button type="button" className="list-row" onClick={() => onSelect?.(row.id)}>
                <span className="list-label">{row.label}</span>
                {row.detail ? <span className="list-detail">{row.detail}</span> : null}
              </button>
            </li>
          ))
        )}
      </ul>
    </div>
  );
}
