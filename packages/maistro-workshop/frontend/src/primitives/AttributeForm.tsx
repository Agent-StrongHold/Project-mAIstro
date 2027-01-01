import type { AttributeField } from "./types";

type Props = {
  readonly label: string;
  readonly fields: readonly AttributeField[];
  readonly onChange?: (key: string, value: string) => void;
};

export function AttributeForm({ label, fields, onChange }: Props) {
  return (
    <div className="primitive-attr-form" aria-label={label}>
      <span>{label}</span>
      {fields.map((field) => (
        <label key={field.key} className="attr-row">
          <span>{field.label}</span>
          <input
            type="text"
            aria-label={field.label}
            value={field.value}
            onChange={(e) => onChange?.(field.key, e.target.value)}
          />
        </label>
      ))}
    </div>
  );
}
