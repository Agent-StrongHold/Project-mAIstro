import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { MusicVideoPage } from "../src/templates/music-video/MusicVideoPage";
import { musicVideoTools } from "../src/templates/music-video/tools";

afterEach(() => {
  cleanup();
});

describe("MusicVideoPage", () => {
  it("makes Canvas compositor the primary largest surface", () => {
    const tools = musicVideoTools("p1");
    const compositor = tools.find((t) => t.id === "compositor")!;
    expect(compositor.role).toBe("primary");
    for (const t of tools) {
      if (t.id === "compositor") continue;
      expect(t.role).toBe("support");
      expect(t.layout.w * t.layout.h).toBeLessThan(
        compositor.layout.w * compositor.layout.h,
      );
    }
  });

  it("renders compositor stage and supporting tools", () => {
    render(<MusicVideoPage />);
    expect(screen.getByTestId("music-video-canvas")).toBeTruthy();
    expect(screen.getByText("Canvas compositor")).toBeTruthy();
    expect(screen.getByText("Lyrics planner")).toBeTruthy();
    expect(screen.getByText("Song gen")).toBeTruthy();
    expect(screen.getByText("Cost tracker")).toBeTruthy();
    expect(
      screen.getAllByText(/compositor is the main stage/i).length,
    ).toBeGreaterThan(0);
  });

  it("always shows the shared asset shelf on the compositor", () => {
    render(<MusicVideoPage />);
    const shelf = screen.getByTestId("asset-shelf");
    expect(shelf).toBeTruthy();
    expect(within(shelf).getByText("Asset shelf")).toBeTruthy();
    expect(within(shelf).getByText(/Empty bin/i)).toBeTruthy();
  });

  it("does not overlap tool rectangles in the default layout", () => {
    const tools = musicVideoTools("p1");
    for (let i = 0; i < tools.length; i++) {
      for (let j = i + 1; j < tools.length; j++) {
        const a = tools[i]!.layout;
        const b = tools[j]!.layout;
        const overlapX = a.x < b.x + b.w && a.x + a.w > b.x;
        const overlapY = a.y < b.y + b.h && a.y + a.h > b.y;
        expect(
          overlapX && overlapY,
          `${tools[i]!.id} overlaps ${tools[j]!.id}`,
        ).toBe(false);
      }
    }
  });

  it("shows exactly one Ask Agent per empty tool including compositor (R32)", () => {
    render(<MusicVideoPage />);
    const toolCount = musicVideoTools("p1").length;
    expect(screen.getAllByText("Ask Agent to fill this")).toHaveLength(toolCount);
  });

  it("keeps unavailable / generate chrome out of widget faces (R33/R35)", () => {
    render(<MusicVideoPage />);
    const canvas = screen.getByTestId("music-video-canvas");
    expect(within(canvas).queryByText(/Can't run this yet/i)).toBeNull();
    expect(within(canvas).queryByText(/isn't wired/i)).toBeNull();
    expect(within(canvas).queryByText(/Describe what to generate/i)).toBeNull();
    expect(within(canvas).queryByText("Generate song")).toBeNull();
    expect(within(canvas).queryByText("Generate clip")).toBeNull();
  });

  it("surfaces generator unavailability in the bar when the user tries (R35)", () => {
    render(<MusicVideoPage />);
    const song = screen.getByText("Song gen").closest("article")!;
    fireEvent.click(within(song).getByText("Ask Agent to fill this"));
    expect(screen.getByText(/Filling Song gen/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Generate song" }));
    expect(screen.getByText(/Can't run this yet/i)).toBeTruthy();
    expect(within(song).queryByText(/Can't run this yet/i)).toBeNull();
  });

  it("shows dashed primitive slots on the tool when Edit is pressed (R45 B)", () => {
    render(<MusicVideoPage />);
    const cost = screen.getByText("Cost tracker").closest("article")!;
    const editBtn = within(cost)
      .getAllByRole("button")
      .find((b) => b.textContent === "Edit");
    fireEvent.click(editBtn!);
    expect(screen.getByText("Spend table")).toBeTruthy();
    expect(screen.getByText("+ Add a primitive")).toBeTruthy();
  });

  it("dismisses a support tool immediately with Undo; keeps compositor (R43)", () => {
    render(<MusicVideoPage />);
    const inspiration = screen
      .getByText("Inspiration context")
      .closest("article")!;
    fireEvent.click(within(inspiration).getByRole("button", { name: "Dismiss" }));
    expect(screen.queryByText("Inspiration context")).toBeNull();
    expect(screen.getByText(/Inspiration context removed/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByText("Inspiration context")).toBeTruthy();

    const compositor = screen.getByText("Canvas compositor").closest("article")!;
    fireEvent.click(within(compositor).getByRole("button", { name: "Dismiss" }));
    expect(screen.getByText("Canvas compositor")).toBeTruthy();
    expect(
      screen.getByText(/keep it on the page/i),
    ).toBeTruthy();
  });

  it("declares which asset kinds supporting tools publish", () => {
    const tools = musicVideoTools("p1");
    expect(tools.find((t) => t.id === "song_gen")!.publishes).toContain("song");
    expect(tools.find((t) => t.id === "clip_gen")!.publishes).toContain("clip");
    expect(tools.find((t) => t.id === "shot_list")!.publishes).toContain("shot");
    expect(tools.find((t) => t.id === "compositor")!.publishes).toEqual([]);
  });
});
