import type { PrimitiveKind, GeneratorCapability } from "../primitives/types";
import type { ToolLayout } from "../state/types";

/** Core widget ids: `^[a-z][a-z0-9_.-]{0,63}$` (maistro.workshop.model). */
export const WIDGET_ID_RE = /^[a-z][a-z0-9_.-]{0,63}$/;

/** Runtime-minted instance ids: `wi-…` (WidgetInstance). */
export const INSTANCE_ID_RE = /^wi-[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$/;

export type PrimitiveBinding = {
  readonly id: string;
  readonly kind: PrimitiveKind;
  readonly label: string;
  readonly path: string;
};

/**
 * Catalog entry for a reusable widget. Templates name widget ids;
 * they never embed a page implementation.
 */
export type WidgetDefinition = {
  readonly widgetId: string;
  readonly title: string;
  readonly purpose: string;
  readonly version: string;
  readonly host: "project";
  readonly primitives: readonly PrimitiveBinding[];
  readonly publishes: readonly string[];
  readonly generator?: GeneratorCapability;
  readonly acceptsUpload?: boolean;
};

export type TemplateRegion = {
  readonly widgetId: string;
  readonly position: number;
  readonly pinned: boolean;
  readonly layout: ToolLayout;
  readonly role?: "primary" | "support";
};

export type Worksurface = {
  readonly id: string;
  readonly title: string;
  readonly widgets: readonly string[];
};

/** A small named link that opens another template. */
export type TemplateZoomLink = {
  readonly templateId: string;
  readonly label: string;
};

/** Starting tutorial content. The user can edit, delete, or dismiss it. */
export type TemplateTutorial = {
  readonly note: string;
  readonly notes?: Readonly<Record<string, string>>;
  readonly lists?: Readonly<
    Record<string, readonly { readonly id: string; readonly label: string }[]>
  >;
  readonly lyricPart?: {
    readonly label: string;
    readonly text: string;
  };
};

/** Versioned pattern envelope — layout defaults, not a page. */
export type WorkspaceTemplate = {
  readonly templateId: string;
  readonly name: string;
  readonly version: string;
  readonly primaryWidgetId: string | null;
  /** Shown under the project title. Music video names the compositor; others do not. */
  readonly kicker: string;
  readonly welcome: string;
  readonly primaryKeepMessage: string;
  /** When set, filling a support widget mentions where created assets go. */
  readonly assetFlowHint: string | null;
  readonly worksurfaces: readonly Worksurface[];
  readonly layoutDefaults: readonly TemplateRegion[];
  /** Starter pages list the templates they open. Project templates leave this empty. */
  readonly zoomLinks?: readonly TemplateZoomLink[];
  readonly starter?: boolean;
  /** Tutorial content shown on a fresh page. */
  readonly tutorial?: TemplateTutorial;
};

export type ContextMark = "plus" | "minus" | null;

export type ContextLink = {
  readonly id: string;
  readonly fromId: string;
  readonly toId: string;
  readonly fromArrow: boolean;
  readonly toArrow: boolean;
};

export type MaterializedInstance = {
  readonly id: string;
  readonly widgetId: string;
  readonly pinned: boolean;
  readonly moving: boolean;
  readonly layout: ToolLayout;
  readonly role: "primary" | "support";
  readonly mark: ContextMark;
  /** Title-box size. Expand restores restoreLayout when that was saved. */
  readonly shrunk?: boolean;
  readonly restoreLayout?: ToolLayout | null;
  readonly primitives: readonly {
    readonly id: string;
    readonly kind: PrimitiveKind;
    readonly label: string;
    readonly binding: { readonly projectId: string; readonly path: string };
  }[];
};
