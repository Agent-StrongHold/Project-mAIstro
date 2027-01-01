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
  readonly shots: readonly Shot[];
  readonly spend: readonly SpendEvent[];
  readonly script: string;
  readonly lyrics: string;
  readonly songPrompt: string;
  readonly composition: readonly CompositorPlacement[];
  /** User or Agent fill text, keyed by widget id. Never canned. */
  readonly notes: Readonly<Record<string, string>>;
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
    shots: [],
    spend: [],
    script: "",
    lyrics: "",
    songPrompt: "",
    composition: [],
    notes: {},
  };
}

export function compositorShelfAssets(
  project: MusicVideoProject,
): readonly ProjectAsset[] {
  return project.assets;
}
