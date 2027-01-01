import type { AttributeField } from "./types";
import { EmptyAsk } from "./EmptyAsk";

type Props = {
  readonly fields: readonly AttributeField[];
  readonly onAskFill: () => void;
  readonly onChange?: (key: string, value: string) => void;
};

export function AttributeForm({ fields, onAskFill, onChange }: Props) {
  if (fields.length === 0) {
    return <EmptyAsk onAsk={onAskFill} />;
  }
  return (
    <div className="primitive-attr-form">
      {fields.map((field) => (
        <label key={field.key} className="attr-row">
          <span>{field.label}</span>
          <input
            type="text"
            value={field.value}
            onChange={(e) => onChange?.(field.key, e.target.value)}
          />
        </label>
      ))}
    </div>
  );
}
