import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Mic, MicOff, Radio } from "lucide-react";
import { Modal } from "./shared";
import type { VoiceLiveManifest, VoiceLiveStart } from "../lib/voiceLive";
import { endVoiceLiveSession, fetchVoiceLiveManifest, postVoiceLiveEvent, startVoiceLiveSession, voiceLiveErrorDetail } from "../lib/voiceLive";
import type { VoiceLiveTransport, VoiceLiveTransportEvents } from "../lib/voiceLiveTransport";
import { createVoiceLiveTransport } from "../lib/voiceLiveTransport";

// frontend-typed-client: allow the control plate's own phase machine — client-only UI state that no backend schema generates (#2810).
type Phase = "off" | "consent" | "connecting" | "listening" | "replying" | "paused";

// frontend-typed-client: allow the queued-turn record — a client-only dedupe/latency bookkeeping shape (#2810).
type PendingTurn = { text: string; sentAt: number };

// frontend-typed-client: allow the component's own prop contract — a React callback shape, not a wire type (#2810).
type Props = {
  /** The durable chat session (#1822) every spoken turn joins. */
  chatSessionId: string;
  /** Null before Workspace hydration: the plate renders but cannot latch. */
  workspaceId: string | null;
  projectId: string | null;
  /** Send one finalized transcript through the canonical chat stream.
   * `onSettled` reports the canonical Run id, the persisted assistant text
   * for read-back over the live transport (#2810 review), or failure. */
  sendTranscript: (
    text: string,
    onSettled: (runId?: string, failed?: boolean, assistantText?: string) => void,
  ) => void;
};

const ACTIVE: Phase[] = ["listening", "replying", "paused"];

/** The latching hands-free control plate (#2810).
 *
 * One activation latches listening; release does nothing. The second
 * activation ends. The latched control carries a persistent glyph + text and
 * `aria-pressed=true`; the focus ring stays the global one (the pressed style
 * never removes it), the target is 44px, the indicator is text — never color
 * or a waveform alone — and nothing persists to storage, so a reload always
 * comes back Off. Ending — by button, by hiding the tab, by losing the
 * transport — releases tracks, playback, the transport and the provider
 * session, so there is never an orphaned mic. */

export function VoiceLiveControls({ chatSessionId, workspaceId, projectId, sendTranscript }: Props) {
  const [phase, setPhase] = useState<Phase>("off");
  const [manifest, setManifest] = useState<VoiceLiveManifest | null>(null);
  const [muted, setMuted] = useState(false);
  const [alertText, setAlertText] = useState<string | null>(null);
  const [partial, setPartial] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const sessionRef = useRef<VoiceLiveStart | null>(null);
  const transportRef = useRef<(VoiceLiveTransport & { playedSeconds?: number }) | null>(null);
  const phaseRef = useRef<Phase>("off");
  const endingRef = useRef(false);
  const startingRef = useRef(false);
  // Bumped by every teardown (release) so an in-flight startSession /
  // beginListening continuation can detect that it was cancelled or
  // superseded and must not open capture or activate the phase (#2810).
  const startEpochRef = useRef(0);
  const replyStartedAtRef = useRef<number | null>(null);
  const queueRef = useRef<PendingTurn[]>([]);
  const sendingRef = useRef(false);
  const manifestRef = useRef<VoiceLiveManifest | null>(null);
  const sendTranscriptRef = useRef(sendTranscript);

  useEffect(() => {
    phaseRef.current = phase;
  }, [phase]);

  useEffect(() => {
    sendTranscriptRef.current = sendTranscript;
  }, [sendTranscript]);

  const setPhaseSafe = useCallback((next: Phase) => {
    phaseRef.current = next;
    setPhase(next);
  }, []);

  const postEvent = useCallback((kind: string, payload?: Record<string, unknown>) => {
    const session = sessionRef.current;
    if (!session) return;
    void postVoiceLiveEvent(session.live_session_id, session.control_token, kind, payload).catch(
      () => {
        // Telemetry is best-effort; a failed report must never keep the mic.
      },
    );
  }, []);

  const release = useCallback(
    (reason: "ended" | "hidden" | "disconnected") => {
      endingRef.current = true;
      startEpochRef.current += 1;
      const session = sessionRef.current;
      const transport = transportRef.current;
      const played = typeof transport?.playedSeconds === "number" ? transport.playedSeconds : 0;
      transportRef.current = null;
      sessionRef.current = null;
      transport?.close();
      queueRef.current = [];
      sendingRef.current = false;
      replyStartedAtRef.current = null;
      setPartial(null);
      setMuted(false);
      setPhaseSafe("off");
      if (session) {
        const token = session.control_token;
        if (played > 0) {
          void postVoiceLiveEvent(
            session.live_session_id,
            token,
            "provider_usage",
            { value_seconds: Math.round(played * 1000) / 1000 },
          ).catch(() => {});
        }
        void postVoiceLiveEvent(session.live_session_id, token, reason).catch(() => {});
        if (reason === "ended") {
          void endVoiceLiveSession(session.live_session_id, token).catch(() => {});
        }
      }
      window.setTimeout(() => {
        endingRef.current = false;
      }, 0);
    },
    [setPhaseSafe],
  );

  // The dispatcher recurses (next utterance after one settles), so the
  // self-reference goes through a ref set after declaration — the lint rule
  // rejects a callback reading itself before it is declared.
  const dispatchRef = useRef<() => void>(() => {});
  const dispatchNextTurn = useCallback(() => {
    if (sendingRef.current) return;
    const next = queueRef.current.shift();
    if (!next) return;
    sendingRef.current = true;
    const epoch = startEpochRef.current;
    sendTranscriptRef.current(next.text, (runId, failed, assistantText) => {
      // Chat owns the admitted Run even after release. Its completion must
      // not unlock another latch's queue, post telemetry, or speak there.
      if (startEpochRef.current !== epoch) return;
      sendingRef.current = false;
      if (failed) {
        postEvent("turn_failed", { outcome: "stream_failed" });
      } else if (runId) {
        postEvent("turn_committed", { run_id: runId, latency_ms: Date.now() - next.sentAt });
        // Canonical-voice binding (#2810 review): the audio the user hears is
        // the persisted Workspace Agent reply, not a provider-native
        // response — native generation is cancelled by the transport and
        // this is the only path that produces spoken output.
        transportRef.current?.speakReply?.(assistantText ?? "");
      }
      dispatchRef.current();
    });
  }, [postEvent]);
  useEffect(() => {
    dispatchRef.current = dispatchNextTurn;
  }, [dispatchNextTurn]);

  // The transport is constructed once per session, so its event handlers
  // delegate through a ref that always holds the latest closures. The ref is
  // written in an effect (never during render), and the handlers read state
  // through refs so late closures cannot go stale.
  const handlersRef = useRef<VoiceLiveTransportEvents>({});
  const transportEvents = useMemo<VoiceLiveTransportEvents>(
    () => ({
      onSpeechStarted: () => handlersRef.current.onSpeechStarted?.(),
      onPartialTranscript: (text) => handlersRef.current.onPartialTranscript?.(text),
      onFinalTranscript: (text) => handlersRef.current.onFinalTranscript?.(text),
      onReplyStarted: () => handlersRef.current.onReplyStarted?.(),
      onReplyDone: () => handlersRef.current.onReplyDone?.(),
      onCaptureEnded: () => handlersRef.current.onCaptureEnded?.(),
      onClosed: () => handlersRef.current.onClosed?.(),
      onError: (message) => handlersRef.current.onError?.(message),
    }),
    [],
  );

  useEffect(() => {
    handlersRef.current = {
      onSpeechStarted: () => {
        const started = replyStartedAtRef.current;
        if (phaseRef.current === "replying" && started !== null) {
          replyStartedAtRef.current = null;
          postEvent("interrupted", { latency_ms: Math.max(0, Date.now() - started) });
        }
        setPhaseSafe("listening");
        setNotice("Interrupted — listening");
      },
      onPartialTranscript: (text) => {
        // Display only. A partial transcript never executes (#2810).
        setPartial(text);
      },
      onFinalTranscript: (text) => {
        setPartial(null);
        queueRef.current.push({ text, sentAt: Date.now() });
        dispatchNextTurn();
      },
      onReplyStarted: () => {
        replyStartedAtRef.current = Date.now();
        if (phaseRef.current !== "paused") setPhaseSafe("replying");
      },
      onReplyDone: () => {
        replyStartedAtRef.current = null;
        if (phaseRef.current === "replying") setPhaseSafe("listening");
      },
      onClosed: () => {
        if (!endingRef.current) {
          // The transport died on its own: default stop, deliberate restart
          // only (#2810).
          setAlertText("Live voice disconnected. Press Live to start again.");
          release("disconnected");
        }
      },
      onCaptureEnded: () => {
        if (!endingRef.current) {
          // Headset removed / device taken (#2810: handle headset removal):
          // the microphone is gone and will not come back, so the plate must
          // stop and say so rather than keep showing "Listening" over a dead
          // track. Deliberate restart only — never an automatic re-capture,
          // which would re-prompt or grab a different device unasked.
          setAlertText(
            "Live voice microphone was lost (headset removed or device taken). Press Live to start again.",
          );
          release("disconnected");
        }
      },
      onError: (message) => {
        setAlertText(`Live voice provider error: ${message}`);
        release("disconnected");
      },
    };
  });

  const beginListening = useCallback(
    async (start: VoiceLiveStart) => {
      const epoch = startEpochRef.current;
      // Record the issued session before any fallible transport
      // initialization: if construction, connect, or capture fails, the
      // catch block must still send a terminal event to the server so the
      // active-chat reservation is not leaked (409 on later starts).
      sessionRef.current = start;
      try {
        const transport = createVoiceLiveTransport(start, transportEvents);
        transportRef.current = transport;
        await transport.connect();
        if (startEpochRef.current !== epoch) {
          // Cancelled while connecting: never open capture.
          transport.close();
          return;
        }
        await transport.startCapture();
        if (startEpochRef.current !== epoch) {
          transport.close();
          void endVoiceLiveSession(start.live_session_id, start.control_token).catch(() => {});
          return;
        }
      } catch (e) {
        release("disconnected");
        setAlertText(
          e instanceof Error
            ? `Could not open the live audio session: ${e.message}`
            : "Could not open the live audio session.",
        );
        return;
      }
      setPhaseSafe("listening");
      setNotice("Live voice on — listening");
      postEvent("listening");
    },
    // `transportEvents` is a stable memo; release/postEvent/setPhaseSafe are stable.
    [postEvent, release, setPhaseSafe, transportEvents],
  );

  const openConsent = useCallback(async () => {
    setAlertText(null);
    startingRef.current = true;
    try {
      const res = await fetchVoiceLiveManifest();
      if (!res.ok) {
        // No fallback: an unregistered provider answers 409 and the plate
        // says so, because chained transcription is a different mode (#2810).
        setAlertText(`Live voice is unavailable: ${await voiceLiveErrorDetail(res)}`);
        return;
      }
      const loaded = (await res.json()) as VoiceLiveManifest;
      manifestRef.current = loaded;
      setManifest(loaded);
      setPhaseSafe("consent");
    } catch {
      setAlertText("Live voice is unavailable: the server could not be reached.");
    } finally {
      startingRef.current = false;
    }
  }, [setPhaseSafe]);

  const startSession = useCallback(async () => {
    const loaded = manifestRef.current;
    if (!loaded || !chatSessionId || !workspaceId) {
      setPhaseSafe("off");
      return;
    }
    setPhaseSafe("connecting");
    const epoch = startEpochRef.current;
    try {
      const res = await startVoiceLiveSession({
        chat_session_id: chatSessionId,
        workspace_id: workspaceId,
        project_id: projectId ?? undefined,
        consent: {
          provider: loaded.provider,
          acknowledges_destination: true,
          acknowledges_retention: true,
          acknowledges_transcript_policy: true,
          acknowledges_metering: true,
        },
      });
      if (!res.ok) {
        setAlertText(`Live voice could not start: ${await voiceLiveErrorDetail(res)}`);
        setPhaseSafe("off");
        return;
      }
      const start = (await res.json()) as VoiceLiveStart;
      if (startEpochRef.current !== epoch) {
        // Cancelled/superseded while the request was in flight: release the
        // issued session instead of opening the transport.
        void endVoiceLiveSession(start.live_session_id, start.control_token).catch(() => {});
        return;
      }
      await beginListening(start);
    } catch {
      setAlertText("Live voice could not start: the server could not be reached.");
      setPhaseSafe("off");
    }
  }, [beginListening, chatSessionId, projectId, setPhaseSafe, workspaceId]);

  const toggleLatch = useCallback(() => {
    if (startingRef.current) return; // double click while connecting is a no-op
    if (!chatSessionId || !workspaceId) {
      // No durable session to bind to yet: activation is refused, never
      // silently bound to a session that does not exist (#2810).
      setAlertText("Open or create a chat session before starting live voice.");
      return;
    }
    const current = phaseRef.current;
    if (current === "off") {
      void openConsent();
    } else if (ACTIVE.includes(current)) {
      // One activation latches; the second activation ends (#2810).
      release("ended");
      setNotice("Live voice ended");
    }
    // "connecting": a click does nothing — Cancel is the way out.
  }, [chatSessionId, openConsent, release, workspaceId]);

  const cancelConnecting = useCallback(() => {
    if (phaseRef.current === "connecting") {
      // Invalidate the pending start and tear down any partially created
      // transport/session, not just the displayed phase (#2810).
      release("ended");
      setNotice("Live voice start cancelled");
    }
  }, [release]);

  const toggleMute = useCallback(() => {
    const transport = transportRef.current;
    if (phaseRef.current === "paused") {
      setMuted(false);
      transport?.setMuted(false);
      setPhaseSafe("listening");
      setNotice("Listening");
      postEvent("resumed");
    } else if (ACTIVE.includes(phaseRef.current)) {
      // Mute stops the outgoing audio at the track — not merely the
      // visualizer (#2810) — so the provider stops hearing us too.
      setMuted(true);
      transport?.setMuted(true);
      setPhaseSafe("paused");
      setNotice("Muted");
      postEvent("muted");
    }
  }, [postEvent, setPhaseSafe]);

  // Default stop when the tab hides (#2810): deliberate restart only.
  useEffect(() => {
    const onVisibility = () => {
      if (document.hidden && (phaseRef.current === "connecting" || ACTIVE.includes(phaseRef.current))) {
        release("hidden");
        setNotice("Live voice stopped — the tab was hidden");
      }
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      // Unmount (Workspace switch, route change) must never orphan the mic.
      if (phaseRef.current === "connecting" || ACTIVE.includes(phaseRef.current)) release("ended");
    };
  }, [release]);

  // Reset when the chat session under us changes; the old live session is
  // bound to the old chat session and must not leak into the new one.
  useEffect(() => {
    if (phaseRef.current === "connecting" || ACTIVE.includes(phaseRef.current)) release("ended");
  }, [chatSessionId, workspaceId, release]);

  const latched = ACTIVE.includes(phase);
  const liveLabel =
    phase === "connecting"
      ? "Connecting…"
      : phase === "replying"
        ? "Speaking · interrupt"
        : phase === "paused"
          ? "Muted · Resume"
          : latched
            ? "Listening · Live ON"
            : "Live";
  const liveAriaLabel =
    phase === "connecting"
      ? "Connecting to live voice"
      : phase === "replying"
        ? "Interrupt live voice reply"
        : latched
          ? "End live voice"
          : "Start hands-free live voice";

  return (
    <div className="voice-live" data-testid="voice-live-controls">
      <div aria-live="polite" className="sr-only">
        {notice}
      </div>
      {alertText && (
        <div role="alert" className="voice-live-alert" data-testid="voice-live-alert">
          {alertText}
        </div>
      )}
      {partial && (
        <div className="voice-live-partial" role="status" data-testid="voice-live-partial">
          Hearing (not sent): {partial}
        </div>
      )}
      <button
        type="button"
        className={`btn-primary voice-live-toggle${latched ? " voice-live-toggle--latched" : ""}`}
        onClick={toggleLatch}
        aria-pressed={latched}
        aria-label={liveAriaLabel}
        data-testid="voice-live-toggle"
      >
        {latched ? <Radio aria-hidden="true" size={16} /> : <Mic aria-hidden="true" size={16} />}
        <span>{liveLabel}</span>
      </button>
      {latched && (
        <>
          <button
            type="button"
            className="btn voice-live-mute"
            onClick={toggleMute}
            aria-pressed={muted}
            aria-label={muted ? "Resume live voice microphone" : "Mute live voice microphone"}
            data-testid="voice-live-mute"
          >
            {muted ? <MicOff aria-hidden="true" size={16} /> : <Mic aria-hidden="true" size={16} />}
            <span>{muted ? "Resume" : "Mute"}</span>
          </button>
          <button
            type="button"
            className="btn voice-live-end"
            onClick={() => {
              release("ended");
              setNotice("Live voice ended");
            }}
            aria-label="End live voice session"
            data-testid="voice-live-end"
          >
            <span>End</span>
          </button>
        </>
      )}
      {phase === "connecting" && (
        <button
          type="button"
          className="btn voice-live-cancel"
          onClick={cancelConnecting}
          aria-label="Cancel live voice start"
          data-testid="voice-live-cancel"
        >
          <span>Cancel</span>
        </button>
      )}

      <Modal
        open={phase === "consent"}
        onClose={() => {
          setPhaseSafe("off");
        }}
        title="Hands-free live voice"
        description="Before anything is captured, this is where your voice goes and what is kept."
      >
        {manifest && (
          <div className="voice-live-consent" data-testid="voice-live-consent">
            <dl>
              <dt>Provider</dt>
              <dd>{manifest.consent.provider}</dd>
              <dt>Audio destination</dt>
              <dd>{manifest.consent.destination}</dd>
              <dt>Retention</dt>
              <dd>{manifest.consent.retention}</dd>
              <dt>Transcript policy</dt>
              <dd>{manifest.consent.transcript_policy}</dd>
              <dt>Metering</dt>
              <dd>{manifest.consent.metering}</dd>
              <dt>Active Project</dt>
              <dd>{projectId ?? "No Project selected — the session runs at Workspace scope"}</dd>
            </dl>
            <p className="voice-live-consent-note">
              Partial transcripts are never executed. Pressing Start latches
              listening; the second press ends it.
            </p>
            <div className="voice-live-consent-actions">
              <button
                type="button"
                className="btn"
                onClick={() => {
                  setPhaseSafe("off");
                }}
              >
                Cancel
              </button>
              <button type="button" className="btn-primary" onClick={() => void startSession()}>
                Start live voice
              </button>
            </div>
          </div>
        )}
      </Modal>
    </div>
  );
}
