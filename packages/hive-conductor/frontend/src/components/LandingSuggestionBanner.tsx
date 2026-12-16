/**
 * Non-blocking learned-landing proposal (#1050).
 *
 * Shown when immediate Home→surface hops reach the published streak band and
 * the user has not pinned an explicit non-Home default or dismissed this path.
 * Accept PATCHes the durable profile preference; dismiss only suppresses.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { useEventStreamSubscription } from "../context/EventStreamContext";
import { apiPatch } from "../lib/api";
import {
  LANDING_PREF_KEY,
  decideLandingSuggestion,
  landingLabel,
  resolveLandingPath,
} from "../lib/landing";
import { loadProfile } from "../lib/profile";
import {
  clearLandingNavPattern,
  readLandingNavPattern,
  readSuppressedLandingSuggestions,
  subscribeLandingSuggestionTriggers,
  suppressLandingSuggestion,
} from "../lib/uiState";

export function LandingSuggestionBanner() {
  const [path, setPath] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const refresh = useCallback(async () => {
    try {
      const profile = await loadProfile();
      if (!mountedRef.current) return;
      const decision = decideLandingSuggestion({
        pattern: readLandingNavPattern(),
        explicitDefault: resolveLandingPath(profile.preferences?.[LANDING_PREF_KEY]),
        suppressedPaths: readSuppressedLandingSuggestions(),
      });
      setPath(decision.show ? decision.suggestion.path : null);
    } catch {
      if (!mountedRef.current) return;
      setPath(null);
    }
  }, []);

  useEffect(() => {
    // Defer the first read via subscribeLandingSuggestionTriggers so setState
    // is not synchronous in the effect body (react-hooks/set-state-in-effect
    // — #2326 CI warning budget).
    return subscribeLandingSuggestionTriggers(() => void refresh());
  }, [refresh]);

  useEventStreamSubscription("profile.updated", () => {
    void refresh();
  });

  if (!path) return null;

  const accept = async () => {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      await apiPatch("/v1/profile", { field: LANDING_PREF_KEY, value: path });
      clearLandingNavPattern();
      setPath(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save landing preference.");
    } finally {
      setBusy(false);
    }
  };

  const dismiss = () => {
    suppressLandingSuggestion(path);
    setPath(null);
  };

  return (
    <aside
      data-testid="landing-suggestion-banner"
      aria-label="Landing preference suggestion"
      style={{
        margin: "8px 16px 0",
        padding: "10px 14px",
        border: "1px solid var(--rule)",
        background: "var(--paper)",
        display: "flex",
        flexWrap: "wrap",
        gap: 8,
        alignItems: "center",
        fontSize: 13,
      }}
    >
      <span style={{ flex: "1 1 220px" }}>
        You often leave Home for {landingLabel(path)}. Make it your default landing?
      </span>
      <button type="button" data-testid="landing-suggestion-accept" disabled={busy} onClick={() => void accept()}>
        Make default
      </button>
      <button type="button" data-testid="landing-suggestion-dismiss" disabled={busy} onClick={dismiss}>
        Not now
      </button>
      {error ? (
        <span role="alert" style={{ color: "var(--danger)", width: "100%" }}>
          {error}
        </span>
      ) : null}
    </aside>
  );
}
