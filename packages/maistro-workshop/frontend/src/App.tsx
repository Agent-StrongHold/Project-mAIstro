import { WorkshopHost } from "./host/WorkshopHost";
import { getTemplate } from "./templates/store";

/** One screen reads whichever template the query names. */
export function App() {
  const raw =
    typeof window === "undefined"
      ? "music-video"
      : (new URLSearchParams(window.location.search).get("template") ??
        "music-video");
  const templateId = getTemplate(raw) ? raw : "music-video";
  return <WorkshopHost templateId={templateId} />;
}
