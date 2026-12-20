import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { Blocks, ExternalLink, Layers } from "lucide-react";
import { ADDON_CATEGORY_FILTERS, ADDON_LIBRARY_ENTRIES } from "../lib/addonLibrary";
import type { AddonCategory } from "../lib/addonLibrary";
import { Modal } from "./shared";

export function AddonLibraryModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const [category, setCategory] = useState<AddonCategory>("all");

  const entries =
    category === "all"
      ? ADDON_LIBRARY_ENTRIES
      : ADDON_LIBRARY_ENTRIES.filter((entry) => entry.category === category);

  function go(href: string) {
    onClose();
    navigate(href);
  }

  return (
    <Modal
      open={open}
      onClose={onClose}
      title="Template Packs & Connectors Library"
      description="Opt-in Template Packs and à la carte Connectors. Nothing here is enabled by default — enable or configure only what you need."
      wide
    >
      <div className="addon-library" data-testid="addon-library-modal">
        <div className="addon-library-filters" role="tablist" aria-label="Library categories">
          {ADDON_CATEGORY_FILTERS.map((filter) => (
            <button
              key={filter.id}
              type="button"
              role="tab"
              aria-selected={category === filter.id}
              className={`addon-filter-pill${category === filter.id ? " active" : ""}`}
              onClick={() => setCategory(filter.id)}
            >
              {filter.label}
            </button>
          ))}
        </div>

        <div className="addon-library-grid">
          {entries.map((entry) => (
            <article
              key={entry.id}
              className="addon-card"
              data-testid={`addon-card-${entry.id}`}
            >
              <div className="addon-card-top">
                <div className="addon-card-heading">
                  <span className="addon-card-icon" aria-hidden="true">
                    {entry.category === "template_pack" ? (
                      <Layers size={15} strokeWidth={1.6} />
                    ) : (
                      <Blocks size={15} strokeWidth={1.6} />
                    )}
                  </span>
                  <h3 className="addon-card-title">{entry.name}</h3>
                </div>
                <span className="addon-badge addon-badge-off">
                  Available · Off by default
                </span>
              </div>
              <p className="addon-card-tagline">{entry.tagline}</p>
              {entry.includes && entry.includes.length > 0 && (
                <ul className="addon-includes-list" aria-label={`${entry.name} components`}>
                  {entry.includes.map((item) => (
                    <li key={item} className="addon-include-chip">
                      {item}
                    </li>
                  ))}
                </ul>
              )}
              <p className="addon-card-desc">{entry.description}</p>
              <div className="addon-card-actions">
                <button
                  type="button"
                  className="addon-action-primary"
                  onClick={() => go(entry.configureHref)}
                >
                  {entry.configureLabel}
                  <ExternalLink size={13} strokeWidth={1.6} aria-hidden="true" />
                </button>
                {entry.secondaryHref && entry.secondaryLabel && (
                  <button
                    type="button"
                    className="addon-action-secondary"
                    onClick={() => go(entry.secondaryHref!)}
                  >
                    {entry.secondaryLabel}
                  </button>
                )}
              </div>
            </article>
          ))}
        </div>
      </div>
    </Modal>
  );
}
