import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { MusicVideoPage } from "../src/templates/music-video/MusicVideoPage";

afterEach(() => {
  cleanup();
});

describe("MusicVideoPage", () => {
  it("renders the music video canvas and tool chrome", () => {
    render(<MusicVideoPage />);
    expect(screen.getByTestId("music-video-canvas")).toBeTruthy();
    expect(screen.getByText("Lyrics planner")).toBeTruthy();
    expect(screen.getByText("Song gen")).toBeTruthy();
    expect(screen.getByText("Beat & section markers")).toBeTruthy();
    expect(screen.getAllByText("Pin here").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Ask Agent to fill this").length).toBeGreaterThan(0);
  });

  it("shows dashed primitive slots on the tool when Edit is pressed (R45 B)", () => {
    render(<MusicVideoPage />);
    const cost = screen.getByText("Cost tracker").closest("article");
    expect(cost).toBeTruthy();
    const edit = cost!.querySelector("button.btn")!.parentElement!.querySelectorAll("button");
    const editBtn = Array.from(edit).find((b) => b.textContent === "Edit");
    expect(editBtn).toBeTruthy();
    fireEvent.click(editBtn!);
    expect(screen.getByText("Spend table")).toBeTruthy();
    expect(screen.getByText("+ Add a primitive")).toBeTruthy();
    expect(screen.getByText(/Primitives show on the tool/i)).toBeTruthy();
  });

  it("dismisses immediately and offers Undo (R43 / R36)", () => {
    render(<MusicVideoPage />);
    const inspiration = screen.getByText("Inspiration context").closest("article");
    const buttons = inspiration!.querySelectorAll("button");
    const dismiss = Array.from(buttons).find((b) => b.textContent === "Dismiss");
    fireEvent.click(dismiss!);
    expect(screen.queryByText("Inspiration context")).toBeNull();
    expect(screen.getByText(/Inspiration context removed/i)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByText("Inspiration context")).toBeTruthy();
  });

  it("keeps Song gen blocked with an honest unavailable reason", () => {
    render(<MusicVideoPage />);
    const song = screen.getByText("Song gen").closest("article");
    const generate = Array.from(song!.querySelectorAll("button")).find(
      (b) => b.textContent === "Generate song",
    );
    expect(generate).toBeTruthy();
    expect((generate as HTMLButtonElement).disabled).toBe(true);
    expect(song!.textContent).toMatch(/Can't run this yet/i);
  });
});

