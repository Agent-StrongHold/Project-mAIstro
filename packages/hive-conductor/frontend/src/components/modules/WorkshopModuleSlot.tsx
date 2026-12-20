/** Declarative Workshop Module Slot Renderer (`WorkshopModuleSlot`).
 *
 * Resolves every allowlisted `WorkshopModuleId` (Phase 1 & Phase 2) via an
 * exhaustive TypeScript `switch` with a `never` guard. Every module renders
 * completely standalone with all 4 required Workshop trust fields.
 */

import type { AssistPreferences } from "../../lib/assist";
import type { WorkshopModuleSlotProps } from "../../lib/workshopModules";
import { useAssist } from "../../hooks/useWorkshopLayers";
import { AttentionInboxModule } from "./AttentionInboxModule";
import { CommandThreadModule } from "./CommandThreadModule";
import { DiffReviewModule } from "./DiffReviewModule";
import { FleetBoardModule } from "./FleetBoardModule";
import { GateQueueModule } from "./GateQueueModule";
import { GraphCanvasModule } from "./GraphCanvasModule";
import { KanbanModule } from "./KanbanModule";
import { LanePanelModule } from "./LanePanelModule";
import { LibraryModule } from "./LibraryModule";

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
  onApplyHunks,
  onSettleGate,
  onTrunkIncidentAction,
  kanbanItems,
  wipLimits,
  autoActions,
  discoveryProposals,
  campaign,
  onTransitionItem,
  onPinProposal,
  onDismissProposal,
  commandDecisions,
  onSendMessage,
  graphTitle,
  graphNodes,
  graphEdges,
  onSelectNode,
  libraryStatus,
  installedPackIds,
  onInstallPack,
  onUninstallPack,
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
          onTrunkIncidentAction={onTrunkIncidentAction}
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
          onApplyHunks={onApplyHunks}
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
          onTrunkIncidentAction={onTrunkIncidentAction}
          mountedModules={mountedModules}
        />
      );

    case "kanban":
      return (
        <KanbanModule
          workspaceId={workspaceId}
          assist={resolvedAssist}
          streamState={streamState}
          items={kanbanItems}
          wipLimits={wipLimits}
          autoActions={autoActions}
          discoveryProposals={discoveryProposals}
          campaign={campaign}
          onTransitionItem={onTransitionItem}
          onPinProposal={onPinProposal}
          onDismissProposal={onDismissProposal}
          mountedModules={mountedModules}
        />
      );

    case "command-thread":
      return (
        <CommandThreadModule
          workspaceId={workspaceId}
          assist={resolvedAssist}
          streamState={streamState}
          decisions={commandDecisions}
          onSendMessage={onSendMessage}
          mountedModules={mountedModules}
        />
      );

    case "graph-canvas":
      return (
        <GraphCanvasModule
          workspaceId={workspaceId}
          runId={runId}
          assist={resolvedAssist}
          streamState={streamState}
          graphTitle={graphTitle}
          nodes={graphNodes}
          edges={graphEdges}
          onSelectNode={onSelectNode}
          mountedModules={mountedModules}
        />
      );

    case "library":
      return (
        <LibraryModule
          workspaceId={workspaceId}
          assist={resolvedAssist}
          streamState={streamState}
          libraryStatus={libraryStatus}
          installedPackIds={installedPackIds}
          onInstallPack={onInstallPack}
          onUninstallPack={onUninstallPack}
          mountedModules={mountedModules}
        />
      );

    default:
      return assertNeverModule(moduleId);
  }
}
