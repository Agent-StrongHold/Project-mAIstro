import type { MusicVideoProject } from "./projectModel";
import type { MusicVideoToolId } from "./tools";

/** Whether a tool has real project content to show (R32: otherwise one blank Ask). */
export function toolHasContent(
  toolId: MusicVideoToolId,
  project: MusicVideoProject,
): boolean {
  switch (toolId) {
    case "compositor":
      return project.composition.length > 0 || project.assets.length > 0;
    case "inspiration":
      return project.assets.some((a) => a.kind === "still" && Boolean(a.url));
    case "script":
      return project.script.trim().length > 0;
    case "lyrics":
      return project.lyrics.trim().length > 0 || project.sections.length > 0;
    case "song_gen":
      return project.assets.some((a) => a.kind === "song" || a.kind === "audio");
    case "shot_list":
      return project.shots.length > 0;
    case "clip_gen":
      return project.assets.some((a) => a.kind === "clip" && Boolean(a.url));
    case "storyboard":
      return project.assets.some((a) => a.kind === "still" && a.sourceToolId === "storyboard");
    case "look_board":
      return project.assets.some((a) => a.kind === "look" && Boolean(a.url));
    case "lip_sync":
      return project.assets.some((a) => a.kind === "clip" && a.meta.lipSync === "aligned");
    case "beat_markers":
      return project.sections.length > 0;
    case "render_queue":
      return false;
    case "cost_tracker":
      return project.spend.length > 0;
    default:
      return false;
  }
}
