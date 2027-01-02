type Props = {
  readonly label: string;
  readonly value: string;
  readonly onChange: (next: string) => void;
  readonly onSubmit: () => void;
  readonly submitLabel?: string;
};

export function PromptField({
  label,
  value,
  onChange,
  onSubmit,
  submitLabel = "Run",
}: Props) {
  return (
    <div className="primitive-prompt">
      <label className="primitive-field">
        <span>{label}</span>
        <input
          type="text"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          aria-label={label}
        />
      </label>
      <button
        type="button"
        className="btn pri"
        disabled={!value.trim()}
        onClick={onSubmit}
      >
        {submitLabel}
      </button>
    </div>
  );
}
