import { useEffect, useState } from "react";
import { WorkshopHost } from "./host/WorkshopHost";
import { templateIdFromLocation } from "./host/navigate";
import { getTemplate } from "./templates/store";

/** One screen reads whichever template the query names. */
export function App() {
  const readId = () => {
    const raw = templateIdFromLocation("home");
    return getTemplate(raw) ? raw : "home";
  };
  const [templateId, setTemplateId] = useState(readId);

  useEffect(() => {
    const onPop = () => setTemplateId(readId());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  return <WorkshopHost key={templateId} templateId={templateId} />;
}
