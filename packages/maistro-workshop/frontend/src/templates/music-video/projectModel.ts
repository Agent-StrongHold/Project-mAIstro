/**
 * Music video project model — compositor-first.
 *
 * Supporting tools create ProjectAssets; the Canvas compositor consumes them
 * via a shared asset shelf/bin (drag or send-to-compositor). No canned content.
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

/** Unified asset any supporting tool can publish for the compositor. */
export type ProjectAsset = {
  readonly id: string;
  readonly kind: AssetKind;
  readonly label: string;
  /** Media URL when the asset has bytes; null until generated/uploaded. */
  readonly url: string | null;
  /** Tool that created/owns this asset. */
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

/** One placed item on the compositor timeline / stage. */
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
  /** Shared shelf — compositor and tools both read/write here. */
  readonly assets: readonly ProjectAsset[];
  readonly sections: readonly SongSection[];
  readonly shots: readonly Shot[];
  readonly spend: readonly SpendEvent[];
  readonly script: string;
  readonly lyrics: string;
  readonly songPrompt: string;
  /** What the compositor is currently composing from the shelf. */
  readonly composition: readonly CompositorPlacement[];
};

/** Empty project — no canned demo content (R32). */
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
  };
}

/** Assets the compositor can place (media-bearing or structural). */
export function compositorShelfAssets(
  project: MusicVideoProject,
): readonly ProjectAsset[] {
  return project.assets;
}

export function assetsByKind(
  project: MusicVideoProject,
  kind: AssetKind,
): readonly ProjectAsset[] {
  return project.assets.filter((a) => a.kind === kind);
}
