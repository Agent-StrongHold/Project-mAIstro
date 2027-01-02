type Props = {
  readonly label: string;
  readonly actions: readonly string[];
  readonly onAction?: (action: string) => void;
};

export function ActionButtons({ label, actions, onAction }: Props) {
  return (
    <div className="primitive-field">
      <span>{label}</span>
      <div className="primitive-actions">
        {actions.map((action) => (
          <button
            key={action}
            type="button"
            className="btn"
            onClick={() => onAction?.(action)}
          >
            {action}
          </button>
        ))}
      </div>
    </div>
  );
}
