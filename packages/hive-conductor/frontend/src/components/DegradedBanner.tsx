import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Info, X } from "lucide-react";
import { apiGet } from "../lib/api";

// frontend-typed-client: allow /health returns a plain dict (no response_model), so no generated OpenAPI type exists yet for degraded services (#1048 cutover).
type DegradedService = { service: string; reason: string };

/** Calm, dismissible 1-line operating-state strip (#97).
 * Reports optional degraded capabilities from `/health` (such as an
 * unconfigured LLM gateway) without turning the top of the Workshop into a
 * harsh red warning wall. Kept `aria-live="polite"` and deliberately NOT
 * `role="status"` so toast strict-mode selectors stay unique. */
export function DegradedBanner() {
  const [services, setServices] = useState<DegradedService[]>([]);
  const [dismissed, setDismissed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    apiGet<{ degraded_services?: unknown }>("/health")
      .then((h) => {
        if (!cancelled && h && Array.isArray(h.degraded_services)) {
          setServices(h.degraded_services as DegradedService[]);
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, []);

  if (services.length === 0 || dismissed) return null;

  const onlyLlm = services.length === 1 && services[0].service === "llm_gateway";

  return (
    <div className="degraded-banner" aria-live="polite" data-testid="degraded-banner">
      <div className="degraded-banner-row">
        <Info size={14} strokeWidth={1.8} className="degraded-banner-icon" aria-hidden="true" />
        <div className="degraded-banner-text">
          {onlyLlm ? (
            <>
              <span>No LLM provider configured yet</span>
              <span className="degraded-banner-sep" aria-hidden="true">·</span>
              <span className="degraded-banner-reason">
                <code>llm_gateway</code> inactive — configure a provider to enable Agent replies.
              </span>
            </>
          ) : (
            <>
              <span>Optional capabilities unavailable:</span>{" "}
              {services.map((s, idx) => (
                <span key={s.service}>
                  {idx > 0 ? ", " : ""}
                  <code>{s.service}</code>
                  {s.reason ? <span className="degraded-banner-reason"> ({s.reason})</span> : null}
                </span>
              ))}
            </>
          )}
        </div>
        <div className="degraded-banner-actions">
          {onlyLlm && (
            <Link to="/credentials" className="degraded-banner-link">
              Configure provider
            </Link>
          )}
          <button
            type="button"
            className="degraded-banner-dismiss"
            onClick={() => setDismissed(true)}
            aria-label="Dismiss notice"
            title="Dismiss"
          >
            <X size={14} strokeWidth={1.8} aria-hidden="true" />
          </button>
        </div>
      </div>
    </div>
  );
}
