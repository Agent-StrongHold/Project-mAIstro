/**
 * Shared embeddable primitives — typed I/O bound to project data (R44).
 * Tools are assembled from these; the Agent does not invent bespoke UI.
 */

export type PrimitiveKind =
  | "item_list"
  | "thumbnail_strip"
  | "file_picker"
  | "upload"
  | "image_preview"
  | "image_grid"
  | "image_region"
  | "timeline"
  | "media_transport"
  | "audio_strip"
  | "long_text"
  | "prompt_field"
  | "attribute_form"
  | "spend_table"
  | "progress_row"
  | "action_buttons";

/** Binding to project-scoped data. Empty string means unbound. */
export type ProjectBinding = {
  readonly projectId: string;
  readonly path: string;
};

export type PrimitiveSpec = {
  readonly id: string;
  readonly kind: PrimitiveKind;
  readonly label: string;
  readonly binding: ProjectBinding;
  readonly config?: Readonly<Record<string, string>>;
};

export type ItemListRow = {
  readonly id: string;
  readonly label: string;
  readonly detail?: string;
};

export type SpendRow = {
  readonly id: string;
  readonly label: string;
  readonly amountCents: number;
};

export type AttributeField = {
  readonly key: string;
  readonly label: string;
  readonly value: string;
};

export type GeneratorCapability =
  | "song_gen"
  | "clip_gen"
  | "image_gen"
  | "lip_sync"
  | "render_export";

export type CapabilityStatus =
  | { readonly state: "ready" }
  | { readonly state: "unavailable"; readonly reason: string };

/** Honest availability — never invent successful generator output. */
export function capabilityStatus(
  capability: GeneratorCapability,
): CapabilityStatus {
  void capability;
  return {
    state: "unavailable",
    reason: "Can't run this yet — no Workshop generator backend is wired.",
  };
}

export const PRIMITIVE_KIND_LABELS: Record<PrimitiveKind, string> = {
  item_list: "Item list",
  thumbnail_strip: "Thumbnail strip",
  file_picker: "File picker",
  upload: "Upload",
  image_preview: "Image preview",
  image_grid: "Image grid",
  image_region: "Image region / crop",
  timeline: "Timeline",
  media_transport: "Media transport",
  audio_strip: "Audio strip",
  long_text: "Long text",
  prompt_field: "Prompt field",
  attribute_form: "Attribute form",
  spend_table: "Spend table",
  progress_row: "Progress / queue row",
  action_buttons: "Action buttons",
};
