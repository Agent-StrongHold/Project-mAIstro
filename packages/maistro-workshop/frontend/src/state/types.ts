export type Actor = "You" | "Agent" | "Gate" | "System";

export type BarMessage = {
  readonly id: string;
  readonly actor: Actor;
  readonly text: string;
  readonly actions?: readonly BarAction[];
};

export type BarAction = {
  readonly id: string;
  readonly label: string;
  readonly kind?: "primary" | "danger" | "default";
};

export type UndoEntry = {
  readonly label: string;
  readonly restore: () => void;
};

export type ToolLayout = {
  readonly x: number;
  readonly y: number;
  readonly w: number;
  readonly h: number;
};
