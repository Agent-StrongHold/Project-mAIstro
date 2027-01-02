import type { MusicVideoProject } from "./musicVideoProject";

/** Whether a catalog widget has real project content (R32: otherwise one blank Ask). */
export function widgetHasContent(
  widgetId: string,
  project: MusicVideoProject,
): boolean {
  switch (widgetId) {
    case "canvas-compositor":
      return project.composition.length > 0 || project.assets.length > 0;
    case "inspiration":
      return project.assets.some((a) => a.kind === "still" && Boolean(a.url));
    case "script":
      return project.script.trim().length > 0;
    case "lyrics":
      return (
        project.lyricParts.some((part) => part.text.trim().length > 0) ||
        project.lyricOrder.length > 0 ||
        project.lyrics.trim().length > 0 ||
        Boolean(project.notes[widgetId]?.trim())
      );
    case "song-gen":
      return project.assets.some((a) => a.kind === "song" || a.kind === "audio");
    case "shot-list":
      return project.shots.length > 0;
    case "clip-gen":
      return project.assets.some((a) => a.kind === "clip" && Boolean(a.url));
    case "storyboard":
      return project.assets.some(
        (a) => a.kind === "still" && a.sourceToolId === "storyboard",
      );
    case "look-board":
      return project.assets.some((a) => a.kind === "look" && Boolean(a.url));
    case "lip-sync":
      return project.assets.some(
        (a) => a.kind === "clip" && a.meta.lipSync === "aligned",
      );
    case "beat-markers":
      return project.sections.length > 0;
    case "render-queue":
      return false;
    case "cost-tracker":
      return project.spend.length > 0;
    case "research-desk":
      return (project.lists["research.sources"] ?? []).length > 0 || Boolean(project.notes[widgetId]?.trim());
    case "deck":
      return (project.lists["deck.slides"] ?? []).length > 0 || Boolean(project.notes[widgetId]?.trim());
    case "manuscript":
      return (project.lists["manuscript.chapters"] ?? []).length > 0 || Boolean(project.notes[widgetId]?.trim());
    case "plants":
      return (project.lists["plants.rows"] ?? []).length > 0 || Boolean(project.notes[widgetId]?.trim());
    case "holdings":
      return (project.lists["holdings.rows"] ?? []).length > 0 || Boolean(project.notes[widgetId]?.trim());
    default:
      return Boolean(project.notes[widgetId]?.trim());
  }
}

function noteIsTutorial(project: MusicVideoProject, key: string): boolean {
  return project.tutorialNoteKeys.includes(key);
}

/** Tutorial text is for the user to replace. It is not reusable fill. */
export function pageHasReusableFill(project: MusicVideoProject): boolean {
  const userLyrics = project.lyricParts.some(
    (part) => part.tutorial !== true && part.text.trim().length > 0,
  );
  const userNotes = Object.entries(project.notes).some(
    ([key, text]) => key !== "tutorial" && !noteIsTutorial(project, key) && text.trim().length > 0,
  );
  const userLists = Object.values(project.lists).some((rows) =>
    rows.some((row) => row.tutorial !== true),
  );
  return (
    userLyrics ||
    (project.script.trim().length > 0 && !noteIsTutorial(project, "script")) ||
    project.sections.length > 0 ||
    project.shots.length > 0 ||
    project.assets.length > 0 ||
    userNotes ||
    userLists
  );
}
