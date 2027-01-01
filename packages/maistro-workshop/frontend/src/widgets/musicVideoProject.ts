/**
 * Music video project data — compositor-first.
 *
 * Supporting widgets publish ProjectAssets; the Canvas compositor consumes them
 * via a shared asset shelf. No canned content.
 */

export type AssetKind =
  | "song"
  | "section"
  | "lyric_block"
  | "script_beat"
  | "still"
  | "look"
  | "shot"
  | "clip"
  | "audio";

export type ProjectAsset = {
  readonly id: string;
  readonly kind: AssetKind;
  readonly label: string;
  readonly url: string | null;
  readonly sourceToolId: string;
  readonly meta: Readonly<Record<string, string>>;
};

export type SongSection = {
  readonly id: string;
  readonly label: string;
  readonly kind: "intro" | "verse" | "chorus" | "bridge" | "outro" | "other";
  readonly startMs: number;
  readonly endMs: number;
  readonly assetId: string;
};

/** A song part the user added. Chorus, bridge, and hook are optional. */
export type LyricPartKind =
  | "intro"
  | "verse"
  | "pre-chorus"
  | "chorus"
  | "hook"
  | "bridge"
  | "outro"
  | "other";

export type LyricPart = {
  readonly id: string;
  readonly kind: LyricPartKind;
  readonly label: string;
  readonly text: string;
  readonly tutorial?: boolean;
};

export type ListRow = {
  readonly id: string;
  readonly label: string;
  readonly tutorial?: boolean;
};

/** One place in the song. The same part can appear more than once. */
export type LyricCue = {
  readonly id: string;
  readonly partId: string;
};

export const LYRIC_PART_KINDS: readonly LyricPartKind[] = [
  "intro",
  "verse",
  "pre-chorus",
  "chorus",
  "hook",
  "bridge",
  "outro",
  "other",
];

export function lyricPartKindLabel(kind: LyricPartKind): string {
  if (kind === "pre-chorus") return "Pre-chorus";
  return kind.slice(0, 1).toUpperCase() + kind.slice(1);
}

export type Shot = {
  readonly id: string;
  readonly label: string;
  readonly sectionId: string | null;
  readonly referenceAssetId: string | null;
  readonly assetId: string;
};

export type SpendEvent = {
  readonly id: string;
  readonly label: string;
  readonly amountCents: number;
};

export type CompositorPlacement = {
  readonly id: string;
  readonly assetId: string;
  readonly track: number;
  readonly startMs: number;
  readonly endMs: number;
};

export type MusicVideoProject = {
  readonly id: string;
  readonly title: string;
  readonly assets: readonly ProjectAsset[];
  readonly sections: readonly SongSection[];
  readonly lyricParts: readonly LyricPart[];
  readonly lyricOrder: readonly LyricCue[];
  readonly shots: readonly Shot[];
  readonly spend: readonly SpendEvent[];
  readonly script: string;
  readonly lyrics: string;
  readonly songPrompt: string;
  readonly composition: readonly CompositorPlacement[];
  /** User or Agent fill text, keyed by widget id. A fresh template may start with tutorial notes. */
  readonly notes: Readonly<Record<string, string>>;
  /** List rows, keyed by the widget path. A fresh template may start with tutorial rows. */
  readonly lists: Readonly<Record<string, readonly ListRow[]>>;
  /** Note keys that are still tutorial text. Editing the text clears the mark. */
  readonly tutorialNoteKeys: readonly string[];
};

export function emptyMusicVideoProject(
  id = "music-video-demo",
  title = "Music video",
): MusicVideoProject {
  return {
    id,
    title,
    assets: [],
    sections: [],
    lyricParts: [],
    lyricOrder: [],
    shots: [],
    spend: [],
    script: "",
    lyrics: "",
    songPrompt: "",
    composition: [],
    notes: {},
    lists: {},
    tutorialNoteKeys: [],
  };
}

export function lyricsFromOrder(project: MusicVideoProject): string {
  const byId = new Map(project.lyricParts.map((part) => [part.id, part]));
  return project.lyricOrder
    .map((cue) => byId.get(cue.partId)?.text.trim() ?? "")
    .filter((text) => text.length > 0)
    .join("\n\n");
}

export function withLyricText(project: MusicVideoProject): MusicVideoProject {
  return { ...project, lyrics: lyricsFromOrder(project) };
}

export function nextLyricId(
  prefix: string,
  taken: readonly string[],
): string {
  let n = 1;
  while (taken.includes(`${prefix}-${n}`)) n += 1;
  return `${prefix}-${n}`;
}

/** Fill in lyric fields missing from an older saved page. */
export function normalizeMusicVideoProject(
  raw: MusicVideoProject,
): MusicVideoProject {
  const blank = emptyMusicVideoProject(raw.id, raw.title);
  const lyricParts = Array.isArray(raw.lyricParts) ? raw.lyricParts : [];
  const lyricOrder = Array.isArray(raw.lyricOrder) ? raw.lyricOrder : [];
  const merged: MusicVideoProject = {
    ...blank,
    ...raw,
    lyricParts,
    lyricOrder,
    lists: raw.lists && typeof raw.lists === "object" ? raw.lists : {},
    tutorialNoteKeys: Array.isArray(raw.tutorialNoteKeys) ? raw.tutorialNoteKeys : [],
  };
  if (merged.lyricParts.length === 0 && (merged.lyrics ?? "").trim()) {
    const id = "lyric-part-saved";
    return withLyricText({
      ...merged,
      lyricParts: [
        { id, kind: "other", label: "Lyrics", text: merged.lyrics },
      ],
      lyricOrder: [{ id: "lyric-cue-saved", partId: id }],
    });
  }
  return merged;
}

export function compositorShelfAssets(
  project: MusicVideoProject,
): readonly ProjectAsset[] {
  return project.assets;
}
