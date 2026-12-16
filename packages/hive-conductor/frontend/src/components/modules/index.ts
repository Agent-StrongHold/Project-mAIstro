/** Composable Workshop Modules (Phase 1 & Phase 2) registry & slot renderer barrel. */

import type { ComponentType } from "react";
import type {
  AttentionInboxModuleProps,
  CommandThreadModuleProps,
  DiffReviewModuleProps,
  FleetBoardModuleProps,
  GateQueueModuleProps,
  GraphCanvasModuleProps,
  KanbanModuleProps,
  LanePanelModuleProps,
  LibraryModuleProps,
  Phase1WorkshopModuleId,
  Phase2WorkshopModuleId,
} from "../../lib/workshopModules";
import { AttentionInboxModule } from "./AttentionInboxModule";
import { CommandThreadModule } from "./CommandThreadModule";
import { DiffReviewModule } from "./DiffReviewModule";
import { FleetBoardModule } from "./FleetBoardModule";
import { GateQueueModule } from "./GateQueueModule";
import { GraphCanvasModule } from "./GraphCanvasModule";
import { KanbanModule } from "./KanbanModule";
import { LanePanelModule } from "./LanePanelModule";
import { LibraryModule } from "./LibraryModule";
import { WorkshopModuleSlot } from "./WorkshopModuleSlot";

export {
  AttentionInboxModule,
  CommandThreadModule,
  DiffReviewModule,
  FleetBoardModule,
  GateQueueModule,
  GraphCanvasModule,
  KanbanModule,
  LanePanelModule,
  LibraryModule,
  WorkshopModuleSlot,
};

export const WORKSHOP_PHASE1_MODULE_COMPONENTS: {
  "fleet-board": ComponentType<FleetBoardModuleProps>;
  "lane-panel": ComponentType<LanePanelModuleProps>;
  "diff-review": ComponentType<DiffReviewModuleProps>;
  "gate-queue": ComponentType<GateQueueModuleProps>;
  "attention-inbox": ComponentType<AttentionInboxModuleProps>;
} = {
  "fleet-board": FleetBoardModule,
  "lane-panel": LanePanelModule,
  "diff-review": DiffReviewModule,
  "gate-queue": GateQueueModule,
  "attention-inbox": AttentionInboxModule,
};

export const WORKSHOP_PHASE2_MODULE_COMPONENTS: {
  kanban: ComponentType<KanbanModuleProps>;
  "command-thread": ComponentType<CommandThreadModuleProps>;
  "graph-canvas": ComponentType<GraphCanvasModuleProps>;
  library: ComponentType<LibraryModuleProps>;
} = {
  kanban: KanbanModule,
  "command-thread": CommandThreadModule,
  "graph-canvas": GraphCanvasModule,
  library: LibraryModule,
};

export const WORKSHOP_PHASE1_MODULE_IDS: readonly Phase1WorkshopModuleId[] = [
  "fleet-board",
  "lane-panel",
  "diff-review",
  "gate-queue",
  "attention-inbox",
];

export const WORKSHOP_PHASE2_MODULE_IDS: readonly Phase2WorkshopModuleId[] = [
  "kanban",
  "command-thread",
  "graph-canvas",
  "library",
];
