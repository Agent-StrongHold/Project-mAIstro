/** Overview Mode (`Canvas | Tabs`, WS-D5) — zoomable spatial overview map of
 * Home spaces. Clicking any space locks directly back into ordinary Tabs page
 * mode on that space. Fully keyboard-accessible, stays in the accessibility
 * tree, and respects prefers-reduced-motion. */

import { useState } from "react";
import type { AssistPreferences } from "../../lib/assist";
import { assistText } from "../../lib/assist";
import type { HomeSpace } from "../../lib/homeSpaces";
import { getViewTemplate } from "../../lib/viewTemplates";
import type { WorkshopDataState } from "../../hooks/useWorkshopData";
import type { ZoomLevel } from "../../lib/workshopViewTypes";
import { ActorBadge } from "./PresentationPrimitives";

export function SpacesOverviewMap({
  spaces,
  activeSpaceId,
  data,
  assist,
  onSelectSpace,
  onAddSpace,
}: {
  spaces: readonly HomeSpace[];
  activeSpaceId: string | null;
  data: WorkshopDataState;
  assist: AssistPreferences;
  onSelectSpace: (spaceId: string) => void;
  onAddSpace: () => void;
}) {
  const [zoom, setZoom] = useState<ZoomLevel>("default");

  function spaceMetrics(space: HomeSpace): string {
    switch (space.viewTemplateId) {
      case "stage-board":
        return `${data.backlog.length} work items across 4 canonical columns`;
      case "decision-stack":
        return `${data.attention.length + data.capabilityApprovals.length} waiting decisions`;
      case "timeline-river":
        return `${data.goals.length} goals · ${data.backlog.length} backlog items`;
      case "knowledge-grid":
        return `${data.memories.length} saved research entries`;
      case "focused-editor":
        return "Paper writing surface";
      case "today-list":
        return `${data.attention.length} waiting · ${data.backlog.filter((b) => b.status !== "done").length} active`;
      case "front-page":
      default:
        return "4 editorial slots (Pin & Agent fills gaps)";
    }
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }} data-testid="spaces-overview-map">
      <div className="ws-overview-bar">
        <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
          <strong>
            {assistText("Overview Map — click any space to lock back into Tabs", "Space Map — choose a space to open it", assist)}
          </strong>
          <span style={{ fontSize: 13, color: "var(--muted)" }}>
            Spatial overview over your Home spaces; tabs remain the default working page.
          </span>
        </div>
        <div className="ws-meta-row">
          <div className="ws-segmented" role="group" aria-label="Overview zoom">
            <button
              type="button"
              aria-pressed={zoom === "compact"}
              onClick={() => setZoom("compact")}
            >
              75%
            </button>
            <button
              type="button"
              aria-pressed={zoom === "default"}
              onClick={() => setZoom("default")}
            >
              100%
            </button>
            <button
              type="button"
              aria-pressed={zoom === "expanded"}
              onClick={() => setZoom("expanded")}
            >
              125%
            </button>
          </div>
          <button type="button" className="ws-btn" onClick={onAddSpace}>
            + Add space
          </button>
        </div>
      </div>

      <div className="ws-overview-canvas">
        <div className="ws-overview-grid" data-zoom={zoom}>
          {spaces.map((space) => {
            const tpl = getViewTemplate(space.viewTemplateId);
            const isCurrent = space.id === activeSpaceId;
            return (
              <article
                key={space.id}
                className="ws-card"
                style={{
                  borderColor: isCurrent ? "var(--accent)" : undefined,
                  borderWidth: isCurrent ? 2 : undefined,
                }}
              >
                <div className="ws-meta-row" style={{ justifyContent: "space-between" }}>
                  <span className="ws-river-date-pill">
                    {tpl ? assistText(tpl.name, tpl.plainName, assist) : space.viewTemplateId}
                  </span>
                  <ActorBadge actor="you" assist={assist} />
                </div>
                <h3 style={{ margin: 0, fontSize: 20 }}>{space.name}</h3>
                <p style={{ margin: 0, fontSize: 14, color: "var(--muted)" }}>
                  {spaceMetrics(space)}
                </p>
                <div className="ws-actions-row">
                  <button
                    type="button"
                    className="ws-btn ws-btn-primary"
                    onClick={() => onSelectSpace(space.id)}
                  >
                    Open {space.name}
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      </div>
    </div>
  );
}
