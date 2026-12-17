import { useState } from "react";
import { Moon, Sun } from "lucide-react";
import { resolveAppearance, setAppearance } from "../lib/appearance";
import { resetLook } from "../lib/looks";
import { useLook } from "../hooks/useWorkshopLayers";

/** Compact light/dark appearance switch for the Chrome top bar.
 *
 * A Look is drawn for one scheme, so while one is chosen the switch shows the
 * Look's scheme, and using it switches the Look off: the person asked for the
 * other scheme, and the Workspace's own theme is what has both. */
export function AppearanceToggle() {
  const [chosen, setLocal] = useState(resolveAppearance());
  const look = useLook().active;
  const appearance = look?.scheme ?? chosen;
  const next = appearance === "dark" ? "light" : "dark";

  return (
    <button
      type="button"
      className="chrome-util-btn appearance-toggle"
      onClick={() => {
        if (look) resetLook();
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
