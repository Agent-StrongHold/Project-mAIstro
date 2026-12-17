/**
 * Non-blocking learned-landing proposal (#1050).
 *
 * Shown when immediate Home→surface hops reach the published streak band and
 * the user has not pinned an explicit non-Home default or dismissed this path.
 * Accept PATCHes the durable profile preference; dismiss writes a profile
 * cooldown (plus local suppress) so ignore does not nag every return.
 * Learned defaults are never applied without an explicit accept.
 */

import { useEffect, useRef, useState } from "react";
import { useEventStreamSubscription } from "../context/EventStreamContext";
import { apiPatch } from "../lib/api";
import {
  LANDING_PREF_KEY,
  LEARNED_STREAK_MIN,
  SUGGESTION_COOLDOWN_PREF_KEY,
  decideLandingSuggestion,
  landingLabel,
  mergeSuggestionCooldown,
  resolveLandingPath,
  resolveSuggestionCooldown,
} from "../lib/landing";
import { loadProfile } from "../lib/profile";
import {
  LANDING_NAV_PATTERN_KEY,
  LANDING_SUGGESTION_SUPPRESSED_KEY,
  LANDING_UI_STATE_EVENT,
  readLandingNavPattern,
  readSuppressedLandingSuggestions,
  suppressLandingSuggestion,
} from "../lib/uiState";

export function LandingSuggestionBanner() {
  const [path, setPath] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Event-driven refresh closes over a stable callback; read live busy/error
  // so a failed dismiss is not wiped by a subsequent storage/local event.
  // Refs sync after commit — react-hooks/refs forbids ref writes during render.
  const busyRef = useRef(busy);
  const errorRef = useRef(error);
  useEffect(() => {
    busyRef.current = busy;
    errorRef.current = error;
  }, [busy, error]);

  const refresh = async () => {
    // Keep a failed dismiss/accept visible — do not let a refresh clear the
    // retry path while the user still needs to re-save the cooldown.
    if (busyRef.current || errorRef.current) return;
    const pattern = readLandingNavPattern();
    const suppressedPaths = readSuppressedLandingSuggestions();
    // Gate the network call on local eligibility: without an active, unsuppressed
    // streak, decideLandingSuggestion can never propose a surface, so skip
    // GET /v1/profile entirely.
    if (!pattern || pattern.streak < LEARNED_STREAK_MIN || suppressedPaths.has(pattern.path)) {
      setPath(null);
      return;
    }
    try {
      const profile = await loadProfile();
      const decision = decideLandingSuggestion({
        pattern,
        explicitDefault: resolveLandingPath(profile.preferences?.[LANDING_PREF_KEY]),
        suppressedPaths,
        cooldownUntilByPath: resolveSuggestionCooldown(
          profile.preferences?.[SUGGESTION_COOLDOWN_PREF_KEY],
        ),
      });
      setPath(decision.show ? decision.suggestion.path : null);
    } catch {
      setPath(null);
    }
  };

  useEffect(() => {
    // Defer the first read so setState is not synchronous in the effect body
    // (react-hooks/set-state-in-effect — #2326 CI warning budget).
    const boot = window.setTimeout(() => void refresh(), 0);
    const onStorage = (e: StorageEvent) => {
      if (
        e.key === LANDING_NAV_PATTERN_KEY ||
        e.key === LANDING_SUGGESTION_SUPPRESSED_KEY
      ) {
        void refresh();
      }
    };
    // Same-tab updates: uiState writers dispatch LANDING_UI_STATE_EVENT so we
    // react immediately without polling GET /v1/profile on an interval.
    const onLocalChange = () => {
      void refresh();
    };
    window.addEventListener("storage", onStorage);
    window.addEventListener(LANDING_UI_STATE_EVENT, onLocalChange);
    return () => {
      window.clearTimeout(boot);
      window.removeEventListener("storage", onStorage);
      window.removeEventListener(LANDING_UI_STATE_EVENT, onLocalChange);
    };
  }, []);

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
      try {
        localStorage.removeItem(LANDING_NAV_PATTERN_KEY);
      } catch {
        // ignore
      }
      setPath(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save landing preference.");
    } finally {
      setBusy(false);
    }
  };

  const dismiss = async () => {
    if (busy) return;
    const target = path;
    setBusy(true);
    setError(null);
    try {
      // Persist the durable cooldown first. Only hide + locally suppress after
      // success so a failed save stays visible and retryable (Codex P2).
      const profile = await loadProfile();
      const next = mergeSuggestionCooldown(
        profile.preferences?.[SUGGESTION_COOLDOWN_PREF_KEY],
        target,
        Date.now(),
      );
      await apiPatch("/v1/profile", {
        field: SUGGESTION_COOLDOWN_PREF_KEY,
        value: next,
      });
      suppressLandingSuggestion(target);
      setPath(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't save suggestion cooldown.");
    } finally {
      setBusy(false);
    }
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
      <button type="button" data-testid="landing-suggestion-dismiss" disabled={busy} onClick={() => void dismiss()}>
        {error ? "Retry Not now" : "Not now"}
      </button>
      {error ? (
        <span role="alert" style={{ color: "var(--danger)", width: "100%" }} data-testid="landing-suggestion-error">
          {error}
        </span>
      ) : null}
    </aside>
  );
}
