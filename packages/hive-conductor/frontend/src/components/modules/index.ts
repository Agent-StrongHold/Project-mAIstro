/** Phase 1 Composable Workshop Modules registry & slot renderer barrel. */

import type { ComponentType } from "react";
import type {
  AttentionInboxModuleProps,
  DiffReviewModuleProps,
  FleetBoardModuleProps,
  GateQueueModuleProps,
  LanePanelModuleProps,
  Phase1WorkshopModuleId,
} from "../../lib/workshopModules";
import { AttentionInboxModule } from "./AttentionInboxModule";
import { DiffReviewModule } from "./DiffReviewModule";
import { FleetBoardModule } from "./FleetBoardModule";
import { GateQueueModule } from "./GateQueueModule";
import { LanePanelModule } from "./LanePanelModule";
import { WorkshopModuleSlot } from "./WorkshopModuleSlot";

export {
  AttentionInboxModule,
  DiffReviewModule,
  FleetBoardModule,
  GateQueueModule,
  LanePanelModule,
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

export const WORKSHOP_PHASE1_MODULE_IDS: readonly Phase1WorkshopModuleId[] = [
  "fleet-board",
  "lane-panel",
  "diff-review",
  "gate-queue",
  "attention-inbox",
];
