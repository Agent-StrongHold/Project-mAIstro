type Props = {
  readonly label: string;
  readonly value?: string;
};

export function ProgressRow({ label, value = "Not started" }: Props) {
  return (
    <div className="primitive-field">
      <span>{label}</span>
      <div className="primitive-progress" aria-label={label}>
        <div className="progress-track" />
        <span className="meta">{value}</span>
      </div>
    </div>
  );
}
