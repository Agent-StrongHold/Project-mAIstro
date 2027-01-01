/**
 * Shared Music video project data — sections/beats, shots, refs, clips, spend.
 * In-memory for slice 1; core/server schemas come later.
 */

export type SongSection = {
  readonly id: string;
  readonly label: string;
  readonly kind: "intro" | "verse" | "chorus" | "bridge" | "outro" | "other";
  readonly startMs: number;
  readonly endMs: number;
};

export type Shot = {
  readonly id: string;
  readonly label: string;
  readonly sectionId: string | null;
  readonly referenceImageId: string | null;
};

export type ProjectRef = {
  readonly id: string;
  readonly kind: "image" | "audio" | "clip" | "look";
  readonly label: string;
  readonly url: string | null;
};

export type Clip = {
  readonly id: string;
  readonly label: string;
  readonly shotId: string | null;
  readonly url: string | null;
};

export type SpendEvent = {
  readonly id: string;
  readonly label: string;
  readonly amountCents: number;
};

export type MusicVideoProject = {
  readonly id: string;
  readonly title: string;
  readonly sections: readonly SongSection[];
  readonly shots: readonly Shot[];
  readonly refs: readonly ProjectRef[];
  readonly clips: readonly Clip[];
  readonly spend: readonly SpendEvent[];
  readonly script: string;
  readonly lyrics: string;
  readonly songPrompt: string;
};

/** Empty project — no canned demo content (R32). */
export function emptyMusicVideoProject(
  id = "music-video-demo",
  title = "Music video",
): MusicVideoProject {
  return {
    id,
    title,
    sections: [],
    shots: [],
    refs: [],
    clips: [],
    spend: [],
    script: "",
    lyrics: "",
    songPrompt: "",
  };
}
