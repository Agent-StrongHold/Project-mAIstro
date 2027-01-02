/** Open a template on the one Workshop screen, and keep Back able to return. */
export function goToTemplate(templateId: string): void {
  const url = new URL(window.location.href);
  url.searchParams.set("template", templateId);
  window.history.pushState({ workshopTemplate: templateId }, "", `${url.pathname}${url.search}`);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

export function templateIdFromLocation(fallback = "home"): string {
  const raw = new URLSearchParams(window.location.search).get("template");
  return raw && raw.length > 0 ? raw : fallback;
}
