import type { WorkspaceTemplate } from "./types";
import {
  emptyMusicVideoProject,
  withLyricText,
  type MusicVideoProject,
} from "../widgets/musicVideoProject";

/** Build the project a template starts with, including tutorial content. */
export function projectFromTemplate(template: WorkspaceTemplate): MusicVideoProject {
  const blank = emptyMusicVideoProject(template.templateId, template.name);
  const tutorial = template.tutorial;
  if (!tutorial) return blank;

  const notes: Record<string, string> = { tutorial: tutorial.note };
  const tutorialNoteKeys = ["tutorial"];
  for (const [key, value] of Object.entries(tutorial.notes ?? {})) {
    notes[key] = value;
    tutorialNoteKeys.push(key);
  }

  const lists: Record<string, { id: string; label: string; tutorial: boolean }[]> = {};
  for (const [path, rows] of Object.entries(tutorial.lists ?? {})) {
    lists[path] = rows.map((row) => ({ ...row, tutorial: true }));
  }

  const scriptNote = tutorial.notes?.script;
  const seeded: MusicVideoProject = {
    ...blank,
    script: scriptNote ?? blank.script,
    notes,
    lists,
    tutorialNoteKeys: scriptNote ? [...tutorialNoteKeys, "script"] : tutorialNoteKeys,
  };
  if (!tutorial.lyricPart) return seeded;
  return withLyricText({
    ...seeded,
    lyricParts: [
      {
        id: "lyric-part-tutorial",
        kind: "other",
        label: tutorial.lyricPart.label,
        text: tutorial.lyricPart.text,
        tutorial: true,
      },
    ],
    lyricOrder: [{ id: "lyric-cue-tutorial", partId: "lyric-part-tutorial" }],
  });
}
