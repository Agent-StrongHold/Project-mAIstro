import {
  nextLyricId,
  withLyricText,
  type MusicVideoProject,
  type Shot,
} from "../widgets/musicVideoProject";

const LIST_PATHS: Readonly<Record<string, string>> = {
  "research-desk": "research.sources",
  deck: "deck.slides",
  manuscript: "manuscript.chapters",
  plants: "plants.rows",
  holdings: "holdings.rows",
};

/** Put the user's words into the project. Never invent extra content. */
export function applyUserFill(
  project: MusicVideoProject,
  widgetId: string,
  text: string,
): MusicVideoProject {
  const trimmed = text.trim();
  if (!trimmed) return project;
  if (widgetId === "lyrics") {
    const id = nextLyricId(
      "lyric-part",
      project.lyricParts.map((part) => part.id),
    );
    return withLyricText({
      ...project,
      lyricParts: [
        ...project.lyricParts,
        { id, kind: "other", label: "Lyrics", text: trimmed },
      ],
      lyricOrder: [
        ...project.lyricOrder,
        {
          id: nextLyricId(
            "lyric-cue",
            project.lyricOrder.map((cue) => cue.id),
          ),
          partId: id,
        },
      ],
    });
  }
  if (widgetId === "script") {
    return { ...project, script: trimmed };
  }
  const listPath = LIST_PATHS[widgetId];
  if (listPath) {
    const rows = project.lists[listPath] ?? [];
    return {
      ...project,
      lists: {
        ...project.lists,
        [listPath]: [
          ...rows,
          { id: `${widgetId}-${rows.length + 1}`, label: trimmed },
        ],
      },
    };
  }
  if (widgetId === "shot-list") {
    const shot: Shot = {
      id: `shot-${project.shots.length + 1}`,
      label: trimmed,
      sectionId: null,
      referenceAssetId: null,
      assetId: `shot-asset-${project.shots.length + 1}`,
    };
    return { ...project, shots: [...project.shots, shot] };
  }
  return {
    ...project,
    notes: { ...project.notes, [widgetId]: trimmed },
  };
}

export function reusablePageText(project: MusicVideoProject): string | null {
  if (project.lyrics.trim()) return project.lyrics.trim();
  if (project.script.trim()) return project.script.trim();
  const note = Object.values(project.notes).find((text) => text.trim());
  return note?.trim() ?? null;
}
