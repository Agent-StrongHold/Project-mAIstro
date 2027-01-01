import { WorkshopHost } from "./host/WorkshopHost";

/** One host renders whichever template the route/data names. */
export function App() {
  return <WorkshopHost templateId="music-video" />;
}
