/** Latching hands-free native audio wire shapes (#2810). Under `lib/` for the
 * typed-client ratchet: bare fetch lives here, not in components.
 *
 * The mode is a chat-composer mode, not a second agent: these helpers talk to
 * the live-session control plane only (consent → scoped credentials →
 * lifecycle/telemetry). A finalized audio transcript is sent through the
 * same `/v1/chat/stream` the typed composer uses, so the canonical Run
 * authority never forks. */

export type VoiceLiveConsentSheet = {
  provider: string;
  kind: string;
  destination: string;
  retention: string;
  transcript_policy: string;
  metering: string;
};

export type VoiceLiveManifest = {
  provider: string;
  provider_display_name: string;
  model: string;
  supports_barge_in: boolean;
  consent: VoiceLiveConsentSheet;
};

export type VoiceLiveStart = {
  live_session_id: string;
  chat_session_id: string;
  workspace_id: string;
  project_id: string | null;
  provider_name: string;
  status: string;
  end_reason: string | null;
  expires_at: string;
  remaining_seconds: number;
  /** Control-plane credential: binds session-scoped calls to this session. */
  control_token: string;
  provider: {
    name: string;
    endpoint: string | null;
    model: string;
    credential: string;
    credential_expires_at: string | null;
  };
};

export type VoiceLiveView = {
  live_session_id: string;
  chat_session_id: string;
  workspace_id: string;
  project_id: string | null;
  provider_name: string;
  status: "connecting" | "active" | "paused" | "ended" | "expired";
  end_reason: string | null;
  expires_at: string;
  remaining_seconds: number;
};

export function voiceLiveManifestPath(): string {
  return "/v1/voice/live/manifest";
}

/** The consent sheet payload, or 409 when the deployment registered no
 * native audio provider (the only honest client state then is "unavailable"). */
export function fetchVoiceLiveManifest(): Promise<Response> {
  return fetch("/v1/voice/live/manifest", { credentials: "same-origin" });
}

export function startVoiceLiveSession(body: {
  chat_session_id: string;
  workspace_id: string;
  project_id?: string | null;
  consent: {
    provider: string;
    acknowledges_destination: boolean;
    acknowledges_retention: boolean;
    acknowledges_transcript_policy: boolean;
    acknowledges_metering: boolean;
  };
}): Promise<Response> {
  return fetch("/v1/voice/live/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify(body),
  });
}

export function postVoiceLiveEvent(
  liveSessionId: string,
  controlToken: string,
  kind: string,
  payload?: Record<string, unknown>,
): Promise<Response> {
  return fetch(`/v1/voice/live/sessions/${encodeURIComponent(liveSessionId)}/events`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${controlToken}`,
    },
    credentials: "same-origin",
    keepalive: kind === "ended" || kind === "hidden" || kind === "disconnected",
    body: JSON.stringify(payload ? { kind, payload } : { kind }),
  });
}

export function endVoiceLiveSession(
  liveSessionId: string,
  controlToken: string,
): Promise<Response> {
  return fetch(`/v1/voice/live/sessions/${encodeURIComponent(liveSessionId)}`, {
    method: "DELETE",
    headers: { Authorization: `Bearer ${controlToken}` },
    credentials: "same-origin",
  });
}

export function fetchVoiceLiveReport(): Promise<Response> {
  return fetch("/v1/voice/live/report", { credentials: "same-origin" });
}

/** Read one error `detail` out of a failed control-plane response. */
export async function voiceLiveErrorDetail(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string };
    if (typeof body.detail === "string" && body.detail) return body.detail;
  } catch {
    // fall through to the status line
  }
  return `live voice request failed (HTTP ${response.status})`;
}
