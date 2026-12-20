/** Workshop shell sidebar view-model (#2862). Under `lib/` for the
 * typed-client ratchet (the chatUi.ts convention): this is a pure shell
 * view-model driven by the contribution manifest and the lucide icon
 * mapping — never an API entity, so no generated OpenAPI type will ever
 * replace it. */

import type { LucideIcon } from "lucide-react";

export type NavItem = {
  to: string;
  icon: LucideIcon;
  label: string;
  surface?: string;
  scope?: string;
};
