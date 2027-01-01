type Props = {
  readonly label: string;
  readonly value: string;
  readonly placeholder?: string;
  readonly onChange?: (next: string) => void;
};

export function LongText({
  label,
  value,
  placeholder = "",
  onChange,
}: Props) {
  return (
    <label className="primitive-field">
      <span>{label}</span>
      <textarea
        className="primitive-long-text"
        aria-label={label}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange?.(e.target.value)}
        rows={4}
      />
    </label>
  );
}
