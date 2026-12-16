/** Declarative Workshop Module Slot Renderer (`WorkshopModuleSlot`).
 *
 * Resolves any allowlisted `WorkshopModuleId` via an exhaustive TypeScript
 * `switch` with a `never` guard. Phase 1 modules render live; Phase 2 module
 * IDs render an honest unavailable placeholder carrying all 4 required trust
 * fields so unmounted optional modules never crash or silently drop.
 */

import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import { getWorkshopModuleContract } from "../../lib/workshopModules";
import type { WorkshopModuleSlotProps } from "../../lib/workshopModules";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { ActorBadge, TierBadge, WaitAge } from "../views/PresentationPrimitives";
import { AttentionInboxModule } from "./AttentionInboxModule";
import { DiffReviewModule } from "./DiffReviewModule";
import { FleetBoardModule } from "./FleetBoardModule";
import { GateQueueModule } from "./GateQueueModule";
import { LanePanelModule } from "./LanePanelModule";

function assertNeverModule(value: never): never {
  throw new Error(`Unhandled WorkshopModuleId: ${String(value)}`);
}

export function WorkshopModuleSlot({
  moduleId,
  workspaceId,
  runId,
  assist,
  streamState,
  attentionItems,
  mountedModules,
  onSelectRun,
  onSteerAttempt,
  onExportEvidence,
  onHunkDecision,
  onSettleGate,
}: WorkshopModuleSlotProps) {
  const hookAssist = useAssist();
  const resolvedAssist: AssistPreferences = assist ?? hookAssist;

  switch (moduleId) {
    case "fleet-board":
      return (
        <FleetBoardModule
          workspaceId={workspaceId}
          assist={resolvedAssist}
          streamState={streamState}
          selectedRunId={runId}
          onSelectRun={onSelectRun}
          mountedModules={mountedModules}
        />
      );

    case "lane-panel":
      return (
        <LanePanelModule
          workspaceId={workspaceId}
          runId={runId}
          assist={resolvedAssist}
          streamState={streamState}
          onSteerAttempt={onSteerAttempt}
          onExportEvidence={onExportEvidence}
          mountedModules={mountedModules}
        />
      );

    case "diff-review":
      return (
        <DiffReviewModule
          workspaceId={workspaceId}
          runId={runId}
          assist={resolvedAssist}
          streamState={streamState}
          onHunkDecision={onHunkDecision}
          mountedModules={mountedModules}
        />
      );

    case "gate-queue":
      return (
        <GateQueueModule
          workspaceId={workspaceId}
          assist={resolvedAssist}
          streamState={streamState}
          attentionItems={attentionItems}
          onSettleGate={onSettleGate}
          mountedModules={mountedModules}
        />
      );

    case "attention-inbox":
      return (
        <AttentionInboxModule
          workspaceId={workspaceId}
          assist={resolvedAssist}
          streamState={streamState}
          attentionItems={attentionItems}
          onSelectRun={onSelectRun}
          onSettleGate={onSettleGate}
          mountedModules={mountedModules}
        />
      );

    case "kanban":
    case "command-thread":
    case "graph-canvas":
    case "library": {
      const contract = getWorkshopModuleContract(moduleId);
      const label = contract
        ? assistText(contract.name, contract.plainName, resolvedAssist)
        : moduleId;
      return (
        <section
          className="ws-card"
          aria-label={label}
          data-module-id={moduleId}
          data-module-status="unmounted-phase2"
          data-testid={`module-placeholder-${moduleId}`}
        >
          <div className="ws-meta-row">
            <ActorBadge actor="system" assist={resolvedAssist} />
            <TierBadge tier="acts_alone" assist={resolvedAssist} />
            <WaitAge sinceIso={null} />
            <span className="ws-origin-stamp ws-mod-origin" data-origin="workshop.registry">
              workshop.registry
            </span>
          </div>
          <h2 className="ws-mod-title">{label}</h2>
          <p className="ws-mod-empty-copy">
            Optional module &ldquo;{moduleId}&rdquo; is registered in the Workshop catalog and
            ships in Phase 2 (Slice 2G). Execution and gate settlement remain unaffected without it.
          </p>
        </section>
      );
    }

    default:
      return assertNeverModule(moduleId);
  }
}
