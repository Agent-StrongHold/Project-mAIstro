type Props = {
  readonly value: string;
  readonly onChange: (next: string) => void;
  readonly onSubmit: () => void;
  readonly submitLabel?: string;
  readonly disabledReason?: string;
};

export function PromptField({
  value,
  onChange,
  onSubmit,
  submitLabel = "Run",
  disabledReason,
}: Props) {
  const blocked = Boolean(disabledReason);
  return (
    <div className="primitive-prompt">
      <input
        type="text"
        value={value}
        onChange={(e) => onChange(e.target.value)}
        placeholder="Describe what to generate…"
        aria-label="Prompt"
      />
      <button
        type="button"
        className="btn pri"
        disabled={blocked || !value.trim()}
        title={disabledReason}
        onClick={onSubmit}
      >
        {submitLabel}
      </button>
      {blocked ? <p className="hint unavailable">{disabledReason}</p> : null}
    </div>
  );
}
