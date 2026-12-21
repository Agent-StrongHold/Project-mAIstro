/** Consent-gated one-shot browser dictation & composer ergonomics (#2809).
 *
 * Guarantees:
 * - Zero silent audio capture: `startOneShotDictation` refuses unless
 *   `consentGranted` is explicitly true.
 * - One-shot only (`continuous = false`): no always-on capture in M3.
 * - Transcript lands in the composer for review — never auto-sends.
 * - Insecure origin, unsupported browser, denied permission, or capture cancel
 *   always preserve the typed draft and offer keyboard input.
 * - Deterministic fake-audio CI hook via injected factory or
 *   `window.__MAISTRO_TEST_SPEECH_RECOGNITION__`.
 */

import type { VerifiedStreamContext } from "./chatSessions";

export type DictationAvailability =
  | { available: true }
  | {
      available: false;
      reason: "insecure_origin" | "unsupported";
      message: string;
    };

export type DictationErrorCode =
  | "consent_required"
  | "insecure_origin"
  | "unsupported"
  | "denied_permission"
  | "mic_unavailable"
  | "no_speech"
  | "network_error"
  | "cancelled"
  | "context_changed"
  | "unknown";

export type SpeechRecognitionResultLike = {
  results: ArrayLike<ArrayLike<{ transcript: string }>>;
};

export type SpeechRecognitionErrorLike = {
  error?: string;
};

export type SpeechRecognizerLike = {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives?: number;
  onresult: ((event: SpeechRecognitionResultLike) => void) | null;
  onerror: ((event: SpeechRecognitionErrorLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
};

export type SpeechRecognizerFactory = () => SpeechRecognizerLike | null;

export type DictationWindowLike = {
  isSecureContext?: boolean;
  SpeechRecognition?: new () => SpeechRecognizerLike;
  webkitSpeechRecognition?: new () => SpeechRecognizerLike;
  __MAISTRO_TEST_SPEECH_RECOGNITION__?: SpeechRecognizerFactory;
  navigator?: { language?: string };
};

export type DictationSessionHandle = {
  stop: () => void;
  cancel: (reason?: "cancelled" | "context_changed") => void;
};

export type StartDictationOptions = {
  consentGranted: boolean;
  contextKey: string;
  getCurrentContextKey: () => string;
  lang?: string;
  win?: DictationWindowLike;
  factory?: SpeechRecognizerFactory;
  onStart?: () => void;
  onTranscript: (transcript: string) => void;
  onError: (code: DictationErrorCode, message: string) => void;
  onEnd: () => void;
};

function defaultWindow(): DictationWindowLike | undefined {
  if (typeof window === "undefined") return undefined;
  return window as unknown as DictationWindowLike;
}

function resolveFactory(
  win: DictationWindowLike | undefined,
  factory?: SpeechRecognizerFactory,
): SpeechRecognizerFactory | null {
  if (factory) return factory;
  if (!win) return null;
  if (typeof win.__MAISTRO_TEST_SPEECH_RECOGNITION__ === "function") {
    return win.__MAISTRO_TEST_SPEECH_RECOGNITION__;
  }
  const Ctor = win.SpeechRecognition ?? win.webkitSpeechRecognition;
  if (typeof Ctor === "function") {
    return () => new Ctor();
  }
  return null;
}

/** Check whether one-shot browser dictation is available on this origin/browser. */
export function getDictationAvailability(
  win: DictationWindowLike | undefined = defaultWindow(),
  factory?: SpeechRecognizerFactory,
): DictationAvailability {
  if (!win) {
    return {
      available: false,
      reason: "unsupported",
      message: "Browser dictation is unavailable here. Your typed draft is preserved — type instead.",
    };
  }
  if (win.isSecureContext === false) {
    return {
      available: false,
      reason: "insecure_origin",
      message:
        "Microphone dictation requires a secure origin (HTTPS or localhost). Your draft is preserved — use keyboard input instead.",
    };
  }
  if (!resolveFactory(win, factory)) {
    return {
      available: false,
      reason: "unsupported",
      message:
        "This browser does not support built-in dictation. Your typed draft is preserved — use keyboard or OS dictation instead.",
    };
  }
  return { available: true };
}

function mapSpeechError(raw: string | undefined): { code: DictationErrorCode; message: string } {
  switch (raw) {
    case "not-allowed":
    case "service-not-allowed":
      return {
        code: "denied_permission",
        message:
          "Microphone permission was denied. Your draft is preserved — allow mic access or type instead.",
      };
    case "audio-capture":
      return {
        code: "mic_unavailable",
        message:
          "No working microphone was detected. Your draft is preserved — type instead.",
      };
    case "no-speech":
      return {
        code: "no_speech",
        message: "No speech was heard. Your draft is preserved — try Mic again or type.",
      };
    case "network":
      return {
        code: "network_error",
        message:
          "Browser speech service could not be reached. Your draft is preserved — type instead.",
      };
    case "aborted":
      return {
        code: "cancelled",
        message: "Dictation cancelled. Your draft is preserved.",
      };
    default:
      return {
        code: "unknown",
        message: "Dictation stopped unexpectedly. Your draft is preserved — type instead.",
      };
  }
}

/** Start one consent-gated, one-shot dictation capture (#2809).
 *
 * Refuses synchronously without touching any audio API when `consentGranted`
 * is false or when the origin/browser is unsupported.
 */
export function startOneShotDictation(
  options: StartDictationOptions,
): DictationSessionHandle | null {
  if (!options.consentGranted) {
    options.onError(
      "consent_required",
      "Confirm microphone consent before starting dictation.",
    );
    return null;
  }

  const win = options.win ?? defaultWindow();
  const availability = getDictationAvailability(win, options.factory);
  if (!availability.available) {
    options.onError(availability.reason, availability.message);
    return null;
  }

  const make = resolveFactory(win, options.factory);
  const recognizer = make ? make() : null;
  if (!recognizer) {
    options.onError(
      "unsupported",
      "Browser dictation could not initialize. Your draft is preserved — type instead.",
    );
    return null;
  }

  let settled = false;
  let cancelReason: "cancelled" | "context_changed" | null = null;

  recognizer.continuous = false;
  recognizer.interimResults = false;
  recognizer.maxAlternatives = 1;
  recognizer.lang = options.lang ?? win?.navigator?.language ?? "en-US";

  recognizer.onresult = (event: SpeechRecognitionResultLike) => {
    if (settled) return;
    if (options.getCurrentContextKey() !== options.contextKey) {
      settled = true;
      options.onError(
        "context_changed",
        "Context changed during dictation. Captured audio was discarded — dictate again in this view.",
      );
      return;
    }
    const firstResult = event.results?.[0];
    const firstAlt = firstResult?.[0];
    const transcript = typeof firstAlt?.transcript === "string" ? firstAlt.transcript.trim() : "";
    settled = true;
    if (transcript) {
      options.onTranscript(transcript);
    } else {
      options.onError("no_speech", "No speech was heard. Your draft is preserved.");
    }
  };

  recognizer.onerror = (event: SpeechRecognitionErrorLike) => {
    if (settled) return;
    settled = true;
    if (cancelReason === "context_changed") {
      options.onError(
        "context_changed",
        "Context changed during dictation. Captured audio was discarded.",
      );
      return;
    }
    if (cancelReason === "cancelled") {
      options.onError("cancelled", "Dictation cancelled. Your draft is preserved.");
      return;
    }
    const mapped = mapSpeechError(event?.error);
    options.onError(mapped.code, mapped.message);
  };

  recognizer.onend = () => {
    options.onEnd();
  };

  try {
    recognizer.start();
    options.onStart?.();
  } catch {
    settled = true;
    options.onError(
      "mic_unavailable",
      "Could not start microphone capture. Your draft is preserved — type instead.",
    );
    options.onEnd();
    return null;
  }

  return {
    stop: () => {
      try {
        recognizer.stop();
      } catch {
        // Ignore stop after already ended.
      }
    },
    cancel: (reason = "cancelled") => {
      cancelReason = reason;
      if (!settled) {
        settled = true;
        if (reason === "context_changed") {
          options.onError(
            "context_changed",
            "Context changed during dictation. Captured audio was discarded.",
          );
        } else {
          options.onError("cancelled", "Dictation cancelled. Your draft is preserved.");
        }
      }
      try {
        recognizer.abort();
      } catch {
        // Ignore abort after already ended.
      }
    },
  };
}

/** Merge a dictated transcript into an existing typed draft without losing text. */
export function appendTranscriptToDraft(existingDraft: string, transcript: string): string {
  const clean = transcript.trim();
  if (!clean) return existingDraft;
  const trimmedDraft = existingDraft.trimEnd();
  if (!trimmedDraft) return clean;
  const separator = /\s$/.test(existingDraft) ? "" : " ";
  return `${trimmedDraft}${separator}${clean}`;
}

/** IME-safe Enter handling (#2809): Enter sends, Shift+Enter inserts newline,
 * and active IME composition NEVER submits. */
export function shouldSubmitComposerKey(
  event: {
    key: string;
    shiftKey: boolean;
    keyCode?: number;
    nativeEvent?: { isComposing?: boolean; keyCode?: number };
  },
  isComposingRefValue: boolean,
): boolean {
  if (event.key !== "Enter") return false;
  if (event.shiftKey) return false;
  if (isComposingRefValue) return false;
  if (event.nativeEvent?.isComposing) return false;
  if (event.keyCode === 229 || event.nativeEvent?.keyCode === 229) return false;
  return true;
}

/** Context-isolation guard (#2809 AC3): verify that a late stream frame still
 * belongs to the currently active (Workspace, Project, View) before binding. */
export function isFrameForActiveContext(
  frameContext: VerifiedStreamContext | undefined,
  active: { workspaceId: string | null; projectId?: string | null; viewId?: string | null },
  originating: { workspaceId: string; projectId?: string | null; viewId?: string | null },
): boolean {
  const targetWs = frameContext?.workspace_id ?? originating.workspaceId;
  if (!active.workspaceId || targetWs !== active.workspaceId) return false;
  const targetProject = frameContext?.project_id ?? originating.projectId ?? null;
  if (targetProject !== null && targetProject !== (active.projectId ?? null)) return false;
  const targetView = frameContext?.view_id ?? originating.viewId ?? null;
  if (targetView !== null && targetView !== (active.viewId ?? null)) return false;
  return true;
}
