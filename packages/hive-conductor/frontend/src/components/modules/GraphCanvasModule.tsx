/** Phase 2 Composable Workshop Module — Graph Canvas (`graph-canvas`, Slice 2G).
 *
 * Zoomable plain-SVG overview of any BuildersDAG or ADR-062 GraphConfig
 * updated live from the shared Workspace run stream (`useWorkshopStream`).
 * Zero heavy third-party graph dependencies; keyboard-navigable node pills
 * mirror every SVG node cleanly.
 */

import { useState } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import type {
  GraphCanvasEdgeSpec,
  GraphCanvasModuleProps,
  GraphCanvasNodeSpec,
} from "../../lib/workshopModules";
import { evaluateSoftDependencies } from "../../lib/workshopModules";
import type { WorkshopStreamState } from "../../lib/workshopStream";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { useWorkshopStream } from "../../hooks/useWorkshopStream";
import { ActorBadge, TierBadge, WaitAge } from "../views/PresentationPrimitives";

function deriveGraphFromStream(
  explicitRunId: string | null | undefined,
  stream: WorkshopStreamState,
): {
  runId: string | null;
  title: string;
  nodes: GraphCanvasNodeSpec[];
  edges: GraphCanvasEdgeSpec[];
  timestamp: string | null;
} {
  const runs = Object.values(stream.runsById);
  const run =
    (explicitRunId ? stream.runsById[explicitRunId] : undefined) ?? runs[0] ?? null;
  if (!run) {
    return { runId: null, title: "Workflow Graph", nodes: [], edges: [], timestamp: null };
  }
  const entries = Object.entries(run.node_states ?? {});
  const nodes: GraphCanvasNodeSpec[] = entries.map(([nodeId, status]) => ({
    nodeId,
    label: nodeId,
    status,
  }));
  const edges: GraphCanvasEdgeSpec[] = [];
  for (let i = 0; i < nodes.length - 1; i++) {
    const from = nodes[i];
    const to = nodes[i + 1];
    if (from && to) {
      edges.push({ from: from.nodeId, to: to.nodeId });
    }
  }
  return {
    runId: run.run_id,
    title: run.dag_id || run.run_id,
    nodes,
    edges,
    timestamp: run.started_at ?? run.timestamp ?? null,
  };
}

function nodeStrokeColor(status: string | undefined): string {
  const norm = (status ?? "").toLowerCase();
  if (norm === "completed" || norm === "succeeded" || norm === "merge-ready") return "var(--success)";
  if (norm === "failed" || norm === "blocked" || norm === "cancelled") return "var(--danger)";
  if (norm === "running" || norm === "repair" || norm === "verify") return "var(--accent)";
  return "var(--ws-border-strong)";
}

export function GraphCanvasModule({
  workspaceId,
  runId,
  assist,
  streamState,
  graphTitle,
  nodes,
  edges,
  onSelectNode,
  mountedModules,
}: GraphCanvasModuleProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;
  const liveStream = useWorkshopStream(streamState ? null : workspaceId);
  const stream = streamState ?? liveStream;

  const [zoom, setZoom] = useState<number>(1);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const derived = deriveGraphFromStream(runId, stream);
  const resolvedNodes: readonly GraphCanvasNodeSpec[] =
    nodes && nodes.length > 0 ? nodes : derived.nodes;
  const resolvedEdges: readonly GraphCanvasEdgeSpec[] =
    edges && edges.length > 0 ? edges : derived.edges;
  const title = graphTitle || derived.title;

  const softDeps = evaluateSoftDependencies("graph-canvas", mountedModules ?? []);

  // Compute clean deterministic left-to-right coordinates for SVG layout.
  const nodeWidth = 156;
  const nodeHeight = 58;
  const gapX = 56;
  const padX = 24;
  const padY = 28;
  const positions = new Map<string, { x: number; y: number }>();
  resolvedNodes.forEach((node, idx) => {
    const col = idx % 4;
    const row = Math.floor(idx / 4);
    positions.set(node.nodeId, {
      x: padX + col * (nodeWidth + gapX),
      y: padY + row * (nodeHeight + 48),
    });
  });

  const rows = Math.max(1, Math.ceil(resolvedNodes.length / 4));
  const cols = Math.max(1, Math.min(4, resolvedNodes.length));
  const viewBoxWidth = padX * 2 + cols * nodeWidth + Math.max(0, cols - 1) * gapX;
  const viewBoxHeight = padY * 2 + rows * nodeHeight + Math.max(0, rows - 1) * 48;

  return (
    <section
      className="ws-mod-panel"
      aria-label={assistText("Graph Canvas", "Workflow Map", resolvedAssist)}
      data-module-id="graph-canvas"
      data-workspace-id={workspaceId ?? undefined}
      data-standalone={softDeps.mode === "standalone" ? "true" : "false"}
      data-testid="module-graph-canvas"
    >
      <header className="ws-mod-header">
        <div className="ws-mod-title-block">
          <h2 className="ws-mod-title">
            {assistText("Graph Canvas", "Workflow Map", resolvedAssist)} · {title}
          </h2>
          <p className="ws-mod-subtitle">
            {resolvedNodes.length} {resolvedNodes.length === 1 ? "node" : "nodes"} ·{" "}
            {resolvedEdges.length} {resolvedEdges.length === 1 ? "edge" : "edges"} · Zoom{" "}
            {Math.round(zoom * 100)}%
          </p>
        </div>
        <div className="ws-meta-row">
          <div className="ws-segmented" role="group" aria-label="Graph zoom">
            <button
              type="button"
              aria-pressed={zoom === 0.75}
              onClick={() => setZoom(0.75)}
            >
              75%
            </button>
            <button
              type="button"
              aria-pressed={zoom === 1}
              onClick={() => setZoom(1)}
            >
              100%
            </button>
            <button
              type="button"
              aria-pressed={zoom === 1.25}
              onClick={() => setZoom(1.25)}
            >
              125%
            </button>
          </div>
        </div>
      </header>

      <div className="ws-meta-row">
        <ActorBadge actor="system" assist={resolvedAssist} />
        <TierBadge tier="acts_alone" assist={resolvedAssist} />
        <WaitAge sinceIso={derived.timestamp} />
        <span className="ws-origin-stamp ws-mod-origin" data-origin="workshop.stream">
          workshop.stream
        </span>
      </div>

      {resolvedNodes.length === 0 ? (
        <article className="ws-card" data-testid="graph-canvas-empty">
          <p className="ws-mod-empty-copy">
            No active graph nodes yet. Live BuildersDAG and ADR-062 GraphConfig runs render here
            automatically.
          </p>
        </article>
      ) : (
        <div className="ws-card ws-mod-card">
          <div className="ws-mod-svg-wrap" data-zoom={String(zoom)}>
            <svg
              role="img"
              aria-label={`Live workflow graph ${title}`}
              viewBox={`0 0 ${viewBoxWidth} ${viewBoxHeight}`}
              style={{ width: `${Math.round(zoom * 100)}%`, maxWidth: "100%", height: "auto" }}
              data-testid="graph-canvas-svg"
            >
              {resolvedEdges.map((edge, idx) => {
                const src = positions.get(edge.from);
                const dst = positions.get(edge.to);
                if (!src || !dst) return null;
                const x1 = src.x + nodeWidth;
                const y1 = src.y + nodeHeight / 2;
                const x2 = dst.x;
                const y2 = dst.y + nodeHeight / 2;
                return (
                  <g key={`${edge.from}->${edge.to}:${idx}`}>
                    <line
                      x1={x1}
                      y1={y1}
                      x2={x2}
                      y2={y2}
                      stroke="var(--ws-border-strong)"
                      strokeWidth={2}
                    />
                    {edge.label && (
                      <text
                        x={(x1 + x2) / 2}
                        y={(y1 + y2) / 2 - 6}
                        textAnchor="middle"
                        fill="var(--muted)"
                        fontSize="11"
                      >
                        {edge.label}
                      </text>
                    )}
                  </g>
                );
              })}

              {resolvedNodes.map((node) => {
                const pos = positions.get(node.nodeId);
                if (!pos) return null;
                const stroke = nodeStrokeColor(node.status);
                const isSelected = selectedNodeId === node.nodeId;
                return (
                  <g
                    key={node.nodeId}
                    data-graph-node={node.nodeId}
                    data-node-status={node.status ?? "pending"}
                  >
                    <rect
                      x={pos.x}
                      y={pos.y}
                      width={nodeWidth}
                      height={nodeHeight}
                      rx={10}
                      fill={isSelected ? "var(--ws-accent-tint)" : "var(--surface)"}
                      stroke={stroke}
                      strokeWidth={isSelected ? 3 : 2}
                    />
                    <text
                      x={pos.x + 12}
                      y={pos.y + 24}
                      fill="var(--fg)"
                      fontSize="13"
                      fontWeight="700"
                    >
                      {node.label.slice(0, 18)}
                    </text>
                    <text
                      x={pos.x + 12}
                      y={pos.y + 44}
                      fill="var(--muted)"
                      fontSize="11"
                    >
                      {node.status ?? "pending"}
                      {node.lane ? ` · ${node.lane}` : ""}
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>

          {/* Keyboard-accessible node selector row */}
          <div className="ws-meta-row" data-testid="graph-canvas-node-controls">
            {resolvedNodes.map((node) => (
              <button
                key={node.nodeId}
                type="button"
                className={`ws-btn${selectedNodeId === node.nodeId ? " ws-btn-primary" : ""}`}
                aria-pressed={selectedNodeId === node.nodeId}
                onClick={() => {
                  setSelectedNodeId(node.nodeId);
                  onSelectNode?.(node.nodeId);
                }}
              >
                {node.label}: {node.status ?? "pending"}
              </button>
            ))}
          </div>
        </div>
      )}
    </section>
  );
}
