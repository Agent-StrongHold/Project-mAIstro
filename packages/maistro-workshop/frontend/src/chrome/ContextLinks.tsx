import type { ContextLink, MaterializedInstance } from "../templates/types";

type Props = {
  readonly links: readonly ContextLink[];
  readonly instances: readonly MaterializedInstance[];
  readonly onToggleArrow: (linkId: string, end: "from" | "to") => void;
};

function center(inst: MaterializedInstance): { x: number; y: number } {
  return {
    x: inst.layout.x + inst.layout.w / 2,
    y: inst.layout.y + inst.layout.h / 2,
  };
}

function orthoPath(
  a: { x: number; y: number },
  b: { x: number; y: number },
): string {
  const midX = Math.round((a.x + b.x) / 2);
  return `M ${a.x} ${a.y} H ${midX} V ${b.y} H ${b.x}`;
}

export function ContextLinks({ links, instances, onToggleArrow }: Props) {
  const byId = new Map(instances.map((inst) => [inst.id, inst]));
  return (
    <svg className="context-links" aria-hidden={links.length === 0}>
      {links.map((link) => {
        const from = byId.get(link.fromId);
        const to = byId.get(link.toId);
        if (!from || !to) return null;
        const a = center(from);
        const b = center(to);
        const filled = link.fromArrow || link.toArrow;
        return (
          <g key={link.id} data-testid="context-link">
            <path
              d={orthoPath(a, b)}
              className={filled ? "link-line dark" : "link-line light"}
              fill="none"
            />
            <circle
              cx={a.x}
              cy={a.y}
              r={6}
              className={link.fromArrow ? "arrow-end filled" : "arrow-end"}
              onClick={() => onToggleArrow(link.id, "from")}
            />
            <circle
              cx={b.x}
              cy={b.y}
              r={6}
              className={link.toArrow ? "arrow-end filled" : "arrow-end"}
              onClick={() => onToggleArrow(link.id, "to")}
            />
          </g>
        );
      })}
    </svg>
  );
}
