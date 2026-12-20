/** Pure UI presentation types shared across Workshop view components.
 *
 * Kept under `src/lib/` so view components under `src/components/views/` never
 * declare local entity shapes inline (Workspace cutover P0.3 typed-client law).
 */

import type { AttentionItem } from "./attention";
import type { CapabilityApproval } from "./approvals";
import type {
  ApprovalTier,
  CanonicalActor,
  CanonicalBacklogStatus,
} from "./viewTemplates";
import type { WorkshopBacklogItem } from "../hooks/useWorkshopData";

export type DecisionCard = {
  id: string;
  title: string;
  detail: string;
  actor: CanonicalActor;
  tier: ApprovalTier;
  authorityNote: string;
  sinceIso: string | null;
  sourceKind: "attention" | "capability" | "backlog_blocked";
  attentionItem?: AttentionItem;
  capabilityItem?: CapabilityApproval;
};

export type FrontPageCandidate = {
  id: string;
  title: string;
  summary: string;
  actor: CanonicalActor;
  tier: ApprovalTier;
  sinceIso: string | null;
  reason: string;
  href: string;
  kindLabel: string;
};

export type PendingAction = {
  prompt: string;
  confirmLabel: string;
  run: () => void;
};

export type ZoomLevel = "compact" | "default" | "expanded";

export type PendingMove = {
  item: WorkshopBacklogItem;
  targetStatus: CanonicalBacklogStatus;
  targetLabel: string;
};

export type TimelineEntry = {
  id: string;
  title: string;
  kindLabel: string;
  actor: CanonicalActor;
  tier: ApprovalTier;
  pinned: boolean;
  sinceIso: string | null;
  dueAt: string | null;
  completedAt: string | null;
};

export type PendingStep = {
  prompt: string;
  confirmLabel: string;
  run: () => Promise<void>;
};
