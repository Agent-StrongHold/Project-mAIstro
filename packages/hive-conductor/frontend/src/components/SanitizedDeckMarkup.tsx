import type { HTMLAttributes } from "react";
import { sanitizeDeckMarkup } from "../lib/deckSanitizer";

export type SanitizedDeckMarkupProps = HTMLAttributes<HTMLDivElement> & {
  /** Presentation-only markup after the allowlist sanitizer has run. */
  markup: string;
};

/**
 * The one reviewed HTML sink in the Conductor UI.
 *
 * Deck content is model/user-authored and therefore untrusted. The sanitizer
 * permits only inert presentation tags, attributes, and CSS before React sees
 * this value. Keep this wrapper narrow: callers must not pass arbitrary HTML
 * directly to `dangerouslySetInnerHTML`.
 */
export function SanitizedDeckMarkup({ markup, ...props }: SanitizedDeckMarkupProps) {
  // eslint-disable-next-line react/no-danger -- reviewed sink; markup is sanitized above.
  return <div {...props} dangerouslySetInnerHTML={{ __html: sanitizeDeckMarkup(markup) }} />;
}
