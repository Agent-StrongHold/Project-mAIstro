/** Opt-in Addons & Connectors Library view-model.
 *
 * Connectors (GitHub, Jira, Confluence, Airtable) and domain demos (PM Fleet,
 * Rooted Craft / Creative Studio) are NEVER default-on in mAIstro's Workshop.
 * Users browse and opt into them explicitly from the Library.
 *
 * Types live under `src/lib/` per the frontend-typed-client ratchet. */

export type AddonCategory = "all" | "connector" | "domain_pack" | "creative";

export type AddonLibraryEntry = {
  id: string;
  name: string;
  category: Exclude<AddonCategory, "all">;
  categoryLabel: string;
  tagline: string;
  description: string;
  configureHref: string;
  configureLabel: string;
  secondaryHref?: string;
  secondaryLabel?: string;
  installedByDefault: false;
};

export const ADDON_LIBRARY_EVENT = "maistro:open-addon-library";
export const AGENT_PROMPT_EVENT = "maistro:agent-prompt";

export function openAddonLibrary(): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(ADDON_LIBRARY_EVENT));
  }
}

export function dispatchAgentPrompt(prompt: string): void {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(AGENT_PROMPT_EVENT, { detail: { prompt } }));
  }
}

export const ADDON_CATEGORY_FILTERS: { id: AddonCategory; label: string }[] = [
  { id: "all", label: "All" },
  { id: "connector", label: "Connectors" },
  { id: "domain_pack", label: "Domain Packs" },
  { id: "creative", label: "Creative & Studio" },
];

export const ADDON_LIBRARY_ENTRIES: AddonLibraryEntry[] = [
  {
    id: "github",
    name: "GitHub",
    category: "connector",
    categoryLabel: "Connector",
    tagline: "Issues, pull requests, and CI checks inside Project worksurfaces.",
    description:
      "Connect a GitHub personal access token or app installation to bind repositories, inspect linked PRs, and monitor checks.",
    configureHref: "/credentials",
    configureLabel: "Configure in Credentials",
    secondaryHref: "/capabilities",
    secondaryLabel: "Capabilities",
    installedByDefault: false,
  },
  {
    id: "jira",
    name: "Jira",
    category: "connector",
    categoryLabel: "Connector",
    tagline: "Optional issue tracking for teams using Atlassian Jira.",
    description:
      "Connect on-prem Jira Server or Atlassian Cloud (via Rovo MCP) to read sprints, tickets, and delivery status on demand.",
    configureHref: "/credentials",
    configureLabel: "Configure in Credentials",
    secondaryHref: "/capabilities",
    secondaryLabel: "Capabilities",
    installedByDefault: false,
  },
  {
    id: "confluence",
    name: "Confluence",
    category: "connector",
    categoryLabel: "Connector",
    tagline: "Optional RFCs, runbooks, and team documentation spaces.",
    description:
      "Grant scoped read access to Confluence spaces when you want agents to reference institutional runbooks and architecture docs.",
    configureHref: "/credentials",
    configureLabel: "Configure in Credentials",
    secondaryHref: "/capabilities",
    secondaryLabel: "Capabilities",
    installedByDefault: false,
  },
  {
    id: "airtable",
    name: "Airtable",
    category: "connector",
    categoryLabel: "Connector",
    tagline: "Optional structured bases and operational status tables.",
    description:
      "Connect scoped Airtable personal access tokens (`data.records:read`) for status trackers and custom registries.",
    configureHref: "/credentials",
    configureLabel: "Configure in Credentials",
    secondaryHref: "/capabilities",
    secondaryLabel: "Capabilities",
    installedByDefault: false,
  },
  {
    id: "pm-fleet-demo",
    name: "PM Fleet Demo",
    category: "domain_pack",
    categoryLabel: "Domain Pack",
    tagline: "Example program-management multi-agent pack (not default-on).",
    description:
      "A reference persona pack built for one specific program-management workflow (intake, research, risk, delivery, reporting). Adopt it only if you want that demo.",
    configureHref: "/capabilities",
    configureLabel: "View in Capabilities",
    installedByDefault: false,
  },
  {
    id: "rooted-craft",
    name: "Rooted Craft / Creative Studio",
    category: "creative",
    categoryLabel: "Creative & Studio",
    tagline: "Visual studio for illustration, slide decks, and fixed-page books.",
    description:
      "Optional creative canvas suite for storyboards, visual artifacts, and deck composition powered by the canvas package.",
    configureHref: "/design-studio",
    configureLabel: "Open Design Studio",
    secondaryHref: "/capabilities",
    secondaryLabel: "Capabilities",
    installedByDefault: false,
  },
];
