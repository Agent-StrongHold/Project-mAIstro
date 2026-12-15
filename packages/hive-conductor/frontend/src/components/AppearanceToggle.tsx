import { useState } from "react";
import { Moon, Sun } from "lucide-react";
import { resolveAppearance, setAppearance } from "../lib/appearance";

/** Compact light/dark appearance switch for the Chrome top bar. */
export function AppearanceToggle() {
  const [appearance, setLocal] = useState(resolveAppearance());
  const next = appearance === "dark" ? "light" : "dark";

  return (
    <button
      type="button"
      className="chrome-util-btn appearance-toggle"
      onClick={() => {
        setAppearance(next);
        setLocal(next);
      }}
      title={`Switch to ${next} mode`}
      aria-label={`Switch to ${next} mode`}
    >
      <span aria-hidden="true" style={{ display: "inline-flex", alignItems: "center" }}>
        {appearance === "dark" ? <Sun size={14} strokeWidth={1.7} /> : <Moon size={14} strokeWidth={1.7} />}
      </span>
      <span className="chrome-util-label">{appearance === "dark" ? "Light" : "Dark"}</span>
    </button>
  );
}
