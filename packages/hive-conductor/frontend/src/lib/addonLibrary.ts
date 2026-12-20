/** Opt-in Template Packs & Connectors Library view-model.
 *
 * Template Packs (Socials, Artist, Engineering, PM, Shop) and à la carte
 * Connectors (GitHub, Jira, Confluence, Airtable) are NEVER default-on in
 * mAIstro's Workshop. Users browse and opt into them explicitly from Library.
 *
 * Types live under `src/lib/` per the frontend-typed-client ratchet. */

export type AddonCategory = "all" | "template_pack" | "connector";

export type AddonLibraryEntry = {
  id: string;
  name: string;
  category: Exclude<AddonCategory, "all">;
  categoryLabel: string;
  tagline: string;
  description: string;
  includes?: string[];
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
  { id: "template_pack", label: "Template Packs" },
  { id: "connector", label: "Connectors" },
];

export const ADDON_LIBRARY_ENTRIES: AddonLibraryEntry[] = [
  {
    id: "socials-pack",
    name: "Socials Pack",
    category: "template_pack",
    categoryLabel: "Template Pack",
    tagline: "Instagram, TikTok, YouTube, Facebook, X",
    description:
      "Opt-in social publishing templates, content calendars, and channel queue views across Instagram, TikTok, YouTube, Facebook, and X.",
    includes: ["Instagram", "TikTok", "YouTube", "Facebook", "X"],
    configureHref: "/capabilities",
    configureLabel: "Explore in Capabilities",
    secondaryHref: "/credentials",
    secondaryLabel: "Credentials",
    installedByDefault: false,
  },
  {
    id: "artist-pack",
    name: "Artist Pack",
    category: "template_pack",
    categoryLabel: "Template Pack",
    tagline: "Canvas, Generate, Video Edit, Brand/Deck",
    description:
      "Opt-in creative studio templates bringing together visual Canvas composition, media generation, video editing, and brand/deck layouts.",
    includes: ["Canvas", "Generate", "Video Edit", "Brand/Deck"],
    configureHref: "/design-studio",
    configureLabel: "Open Design Studio",
    secondaryHref: "/capabilities",
    secondaryLabel: "Capabilities",
    installedByDefault: false,
  },
  {
    id: "engineering-pack",
    name: "Engineering Pack",
    category: "template_pack",
    categoryLabel: "Template Pack",
    tagline: "GitHub (issue → PR → checks), Runs/CI, Builders",
    description:
      "Opt-in software engineering worksurface connecting GitHub issue → PR → checks flows with Runs/CI monitoring and Builders pipelines.",
    includes: ["GitHub (issue → PR → checks)", "Runs/CI", "Builders"],
    configureHref: "/capabilities",
    configureLabel: "Explore in Capabilities",
    secondaryHref: "/credentials",
    secondaryLabel: "Credentials",
    installedByDefault: false,
  },
  {
    id: "pm-pack",
    name: "PM Pack",
    category: "template_pack",
    categoryLabel: "Template Pack",
    tagline: "Jira, Confluence, Atlassian Rovo, Airtable",
    description:
      "Opt-in product and program delivery templates wired for Jira issues, Confluence spaces, Atlassian Rovo, and Airtable trackers.",
    includes: ["Jira", "Confluence", "Atlassian Rovo", "Airtable"],
    configureHref: "/capabilities",
    configureLabel: "Explore in Capabilities",
    secondaryHref: "/credentials",
    secondaryLabel: "Credentials",
    installedByDefault: false,
  },
  {
    id: "shop-pack",
    name: "Shop Pack",
    category: "template_pack",
    categoryLabel: "Template Pack",
    tagline: "Storefront, Orders, Pricing & Catalog",
    description:
      "Opt-in commerce operations templates for storefront management, order tracking, pricing updates, and product catalog workflows.",
    includes: ["Storefront", "Orders", "Pricing & Catalog"],
    configureHref: "/capabilities",
    configureLabel: "Explore in Capabilities",
    secondaryHref: "/credentials",
    secondaryLabel: "Credentials",
    installedByDefault: false,
  },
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
];
