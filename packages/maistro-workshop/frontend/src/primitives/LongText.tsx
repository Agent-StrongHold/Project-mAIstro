import { EmptyAsk } from "./EmptyAsk";

type Props = {
  readonly value: string;
  readonly placeholder?: string;
  readonly onAskFill: () => void;
  readonly onChange?: (next: string) => void;
  readonly readOnly?: boolean;
};

export function LongText({
  value,
  placeholder = "Empty",
  onAskFill,
  onChange,
  readOnly = false,
}: Props) {
  if (!value.trim()) {
    return <EmptyAsk onAsk={onAskFill} />;
  }
  return (
    <textarea
      className="primitive-long-text"
      value={value}
      placeholder={placeholder}
      readOnly={readOnly}
      onChange={(e) => onChange?.(e.target.value)}
      rows={6}
    />
  );
}
