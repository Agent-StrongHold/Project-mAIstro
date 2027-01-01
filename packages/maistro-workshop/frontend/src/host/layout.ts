import type { ToolLayout } from "../state/types";

export const CANVAS_W = 1260;
export const CANVAS_H = 1100;
export const SNAP = 8;
const PAD = 12;
const MIN_W = 160;
const MIN_H = 96;

export type LayoutRow = {
  readonly id: string;
  readonly pinned: boolean;
  readonly layout: ToolLayout;
  readonly role: "primary" | "support";
};

export function snap(n: number): number {
  return Math.round(n / SNAP) * SNAP;
}

export function clampLayout(layout: ToolLayout): ToolLayout {
  const w = Math.max(MIN_W, Math.min(layout.w, CANVAS_W - PAD * 2));
  const h = Math.max(MIN_H, Math.min(layout.h, CANVAS_H - PAD * 2));
  const x = Math.max(0, Math.min(snap(layout.x), CANVAS_W - w));
  const y = Math.max(0, Math.min(snap(layout.y), CANVAS_H - h));
  return { x, y, w: snap(w), h: snap(h) };
}

function overlaps(a: ToolLayout, b: ToolLayout): boolean {
  return a.x < b.x + b.w && a.x + a.w > b.x && a.y < b.y + b.h && a.y + a.h > b.y;
}

function fits(layout: ToolLayout, occupied: readonly ToolLayout[]): boolean {
  if (layout.x < 0 || layout.y < 0) return false;
  if (layout.x + layout.w > CANVAS_W || layout.y + layout.h > CANVAS_H) {
    return false;
  }
  return !occupied.some((other) => overlaps(layout, other));
}

function findSpot(
  w: number,
  h: number,
  occupied: readonly ToolLayout[],
  prefer?: ToolLayout,
): ToolLayout {
  if (prefer && fits(prefer, occupied)) return prefer;
  for (let y = PAD; y + h <= CANVAS_H; y += SNAP) {
    for (let x = PAD; x + w <= CANVAS_W; x += SNAP) {
      const layout = { x, y, w, h };
      if (fits(layout, occupied)) return layout;
    }
  }
  return clampLayout({ x: PAD, y: PAD, w, h });
}

/** Keep current positions when they do not overlap; place only colliding widgets. */
export function placeKeepingRoom<T extends LayoutRow>(rows: readonly T[]): T[] {
  const occupied: ToolLayout[] = [];
  const next = new Map<string, ToolLayout>();
  const ordered = rows.slice().sort((a, b) => {
    if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
    if (a.role === "primary" && b.role !== "primary") return -1;
    if (b.role === "primary" && a.role !== "primary") return 1;
    return 0;
  });
  for (const row of ordered) {
    const layout = fits(row.layout, occupied)
      ? row.layout
      : findSpot(row.layout.w, row.layout.h, occupied);
    next.set(row.id, layout);
    occupied.push(layout);
  }
  return rows.map((row) => ({ ...row, layout: next.get(row.id) ?? row.layout }));
}

/** Agent arrangement of unpinned widgets. Pinned keep position and size. */
export function layoutUnpinned<T extends LayoutRow>(rows: readonly T[]): T[] {
  const occupied: ToolLayout[] = rows
    .filter((row) => row.pinned)
    .map((row) => row.layout);
  const unpinned = rows
    .filter((row) => !row.pinned)
    .slice()
    .sort((a, b) => {
      if (a.role === "primary" && b.role !== "primary") return -1;
      if (b.role === "primary" && a.role !== "primary") return 1;
      return a.layout.y - b.layout.y || a.layout.x - b.layout.x;
    });

  const placed = new Map<string, ToolLayout>();
  for (const row of unpinned) {
    const size = {
      w: row.role === "primary" ? Math.max(row.layout.w, 640) : row.layout.w,
      h: row.role === "primary" ? Math.max(row.layout.h, 360) : row.layout.h,
    };
    const prefer =
      row.role === "primary"
        ? { x: PAD, y: PAD, w: size.w, h: size.h }
        : { ...row.layout, w: size.w, h: size.h };
    const next = findSpot(size.w, size.h, occupied, prefer);
    placed.set(row.id, next);
    occupied.push(next);
  }

  return rows.map((row) => {
    const layout = placed.get(row.id);
    return layout ? { ...row, layout } : row;
  });
}

export function zoomedLayout(): ToolLayout {
  return { x: 8, y: 8, w: CANVAS_W - 16, h: CANVAS_H - 16 };
}
