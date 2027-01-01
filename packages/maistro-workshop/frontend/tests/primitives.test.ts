import { describe, expect, it } from "vitest";
import {
  PRIMITIVE_KIND_LABELS,
  capabilityStatus,
  type PrimitiveKind,
} from "../src/primitives/types";
import { emptyMusicVideoProject } from "../src/templates/music-video/projectModel";
import { musicVideoTools } from "../src/templates/music-video/tools";

describe("capabilityStatus", () => {
  it("never claims generators are ready in slice 1", () => {
    for (const cap of ["song_gen", "clip_gen", "image_gen", "lip_sync", "render_export"] as const) {
      const status = capabilityStatus(cap);
      expect(status.state).toBe("unavailable");
      if (status.state === "unavailable") {
        expect(status.reason.toLowerCase()).toContain("can't run this yet");
      }
    }
  });
});

describe("primitive catalog labels", () => {
  it("labels every primitive kind", () => {
    const kinds = Object.keys(PRIMITIVE_KIND_LABELS) as PrimitiveKind[];
    expect(kinds.length).toBeGreaterThanOrEqual(12);
    for (const kind of kinds) {
      expect(PRIMITIVE_KIND_LABELS[kind].length).toBeGreaterThan(0);
    }
  });
});

describe("music video template wiring", () => {
  it("starts with an empty project (no canned content)", () => {
    const project = emptyMusicVideoProject();
    expect(project.sections).toEqual([]);
    expect(project.shots).toEqual([]);
    expect(project.refs).toEqual([]);
    expect(project.clips).toEqual([]);
    expect(project.spend).toEqual([]);
    expect(project.script).toBe("");
    expect(project.lyrics).toBe("");
  });

  it("composes every tool from at least one primitive binding", () => {
    const tools = musicVideoTools("p1");
    expect(tools.map((t) => t.id)).toContain("lyrics");
    expect(tools.map((t) => t.id)).toContain("song_gen");
    expect(tools.map((t) => t.id)).toContain("beat_markers");
    expect(tools.map((t) => t.id)).toContain("cost_tracker");
    for (const tool of tools) {
      expect(tool.primitives.length).toBeGreaterThan(0);
      for (const prim of tool.primitives) {
        expect(prim.binding.projectId).toBe("p1");
        expect(prim.kind in PRIMITIVE_KIND_LABELS).toBe(true);
      }
    }
  });
});
