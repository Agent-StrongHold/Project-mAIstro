import test from "node:test";
import assert from "node:assert/strict";
import {
  appendTranscriptToDraft,
  getDictationAvailability,
  isFrameForActiveContext,
  shouldSubmitComposerKey,
  startOneShotDictation,
} from "../src/lib/dictation.ts";
import { projectViewAdaptivePath } from "../src/lib/composition.ts";

function makeFakeRecognizer() {
  const state = {
    started: false,
    stopped: false,
    aborted: false,
    instance: null,
  };
  const recognizer = {
    lang: "",
    continuous: true,
    interimResults: true,
    maxAlternatives: 1,
    onresult: null,
    onerror: null,
    onend: null,
    start() {
      state.started = true;
    },
    stop() {
      state.stopped = true;
      this.onend?.();
    },
    abort() {
      state.aborted = true;
      this.onend?.();
    },
  };
  state.instance = recognizer;
  return state;
}

test("dictation refuses capture without explicit consent (zero silent audio capture)", () => {
  const fake = makeFakeRecognizer();
  const errors = [];
  const handle = startOneShotDictation({
    consentGranted: false,
    contextKey: "ws1:p1:wv-overview",
    getCurrentContextKey: () => "ws1:p1:wv-overview",
    win: { isSecureContext: true },
    factory: () => fake.instance,
    onTranscript: () => {
      throw new Error("must not receive transcript without consent");
    },
    onError: (code, message) => errors.push({ code, message }),
    onEnd: () => {},
  });

  assert.equal(handle, null);
  assert.equal(fake.started, false);
  assert.equal(errors.length, 1);
  assert.equal(errors[0].code, "consent_required");
});

test("dictation availability distinguishes insecure origin, unsupported browser, and supported", () => {
  const insecure = getDictationAvailability({ isSecureContext: false });
  assert.equal(insecure.available, false);
  assert.equal(insecure.reason, "insecure_origin");

  const unsupported = getDictationAvailability({ isSecureContext: true });
  assert.equal(unsupported.available, false);
  assert.equal(unsupported.reason, "unsupported");

  const fake = makeFakeRecognizer();
  const supported = getDictationAvailability(
    { isSecureContext: true },
    () => fake.instance,
  );
  assert.equal(supported.available, true);
});

test("one-shot fake-audio dictation appends transcript to draft without auto-sending", () => {
  const fake = makeFakeRecognizer();
  let draft = "Review PR #81";
  let startedCount = 0;
  let endedCount = 0;
  const errors = [];

  const handle = startOneShotDictation({
    consentGranted: true,
    contextKey: "ws1:p1:wv-overview",
    getCurrentContextKey: () => "ws1:p1:wv-overview",
    win: { isSecureContext: true, navigator: { language: "en-US" } },
    factory: () => fake.instance,
    onStart: () => {
      startedCount += 1;
    },
    onTranscript: (transcript) => {
      draft = appendTranscriptToDraft(draft, transcript);
    },
    onError: (code, message) => errors.push({ code, message }),
    onEnd: () => {
      endedCount += 1;
    },
  });

  assert.ok(handle);
  assert.equal(fake.started, true);
  assert.equal(startedCount, 1);
  assert.equal(fake.instance.continuous, false);
  assert.equal(fake.instance.interimResults, false);

  fake.instance.onresult?.({
    results: [[{ transcript: "and bring recent runs here" }]],
  });
  fake.instance.onend?.();

  assert.equal(draft, "Review PR #81 and bring recent runs here");
  assert.equal(errors.length, 0);
  assert.equal(endedCount, 1);
});

test("dictation preserves draft on denied permission and aborts cleanly on context change", () => {
  const fakeDenied = makeFakeRecognizer();
  const deniedErrors = [];
  startOneShotDictation({
    consentGranted: true,
    contextKey: "ws1:p1:wv-overview",
    getCurrentContextKey: () => "ws1:p1:wv-overview",
    win: { isSecureContext: true },
    factory: () => fakeDenied.instance,
    onTranscript: () => {},
    onError: (code, message) => deniedErrors.push({ code, message }),
    onEnd: () => {},
  });
  fakeDenied.instance.onerror?.({ error: "not-allowed" });
  assert.equal(deniedErrors[0].code, "denied_permission");
  assert.match(deniedErrors[0].message, /draft is preserved/i);

  // Mid-capture context switch discards late transcript!
  const fakeSwitch = makeFakeRecognizer();
  let currentKey = "ws1:p1:wv-overview";
  const transcripts = [];
  const switchErrors = [];
  const handle = startOneShotDictation({
    consentGranted: true,
    contextKey: "ws1:p1:wv-overview",
    getCurrentContextKey: () => currentKey,
    win: { isSecureContext: true },
    factory: () => fakeSwitch.instance,
    onTranscript: (t) => transcripts.push(t),
    onError: (code, message) => switchErrors.push({ code, message }),
    onEnd: () => {},
  });
  assert.ok(handle);
  currentKey = "ws1:p1:wv-other";
  fakeSwitch.instance.onresult?.({ results: [[{ transcript: "stale audio" }]] });
  assert.equal(transcripts.length, 0);
  assert.equal(switchErrors[0].code, "context_changed");

  // Explicit cancel aborts recognizer cleanly.
  const fakeCancel = makeFakeRecognizer();
  const cancelErrors = [];
  const cancelHandle = startOneShotDictation({
    consentGranted: true,
    contextKey: "ws1:p1:wv-overview",
    getCurrentContextKey: () => "ws1:p1:wv-overview",
    win: { isSecureContext: true },
    factory: () => fakeCancel.instance,
    onTranscript: () => {},
    onError: (code, message) => cancelErrors.push({ code, message }),
    onEnd: () => {},
  });
  cancelHandle?.cancel("cancelled");
  assert.equal(fakeCancel.aborted, true);
  assert.equal(cancelErrors[0].code, "cancelled");
});

test("IME composition safety: Enter sends, Shift+Enter newlines, IME composition NEVER submits", () => {
  assert.equal(shouldSubmitComposerKey({ key: "Enter", shiftKey: false }, false), true);
  assert.equal(shouldSubmitComposerKey({ key: "Enter", shiftKey: true }, false), false);
  assert.equal(shouldSubmitComposerKey({ key: "Enter", shiftKey: false }, true), false);
  assert.equal(
    shouldSubmitComposerKey(
      { key: "Enter", shiftKey: false, nativeEvent: { isComposing: true } },
      false,
    ),
    false,
  );
  assert.equal(
    shouldSubmitComposerKey({ key: "Enter", shiftKey: false, keyCode: 229 }, false),
    false,
  );
  assert.equal(shouldSubmitComposerKey({ key: "a", shiftKey: false }, false), false);
});

test("late SSE frames are isolated to their originating (Workspace, Project, View) context", () => {
  const origin = { workspaceId: "ws1", projectId: "p1", viewId: "wv-1" };

  assert.equal(
    isFrameForActiveContext(
      { workspace_id: "ws1", project_id: "p1", view_id: "wv-1" },
      { workspaceId: "ws1", projectId: "p1", viewId: "wv-1" },
      origin,
    ),
    true,
  );

  // Switched view -> reject late frame
  assert.equal(
    isFrameForActiveContext(
      { workspace_id: "ws1", project_id: "p1", view_id: "wv-1" },
      { workspaceId: "ws1", projectId: "p1", viewId: "wv-2" },
      origin,
    ),
    false,
  );

  // Switched project -> reject late frame
  assert.equal(
    isFrameForActiveContext(
      { workspace_id: "ws1", project_id: "p1", view_id: "wv-1" },
      { workspaceId: "ws1", projectId: "p2", viewId: "wv-1" },
      origin,
    ),
    false,
  );

  // Switched workspace -> reject late frame
  assert.equal(
    isFrameForActiveContext(
      { workspace_id: "ws1", project_id: "p1", view_id: "wv-1" },
      { workspaceId: "ws2", projectId: "p1", viewId: "wv-1" },
      origin,
    ),
    false,
  );
});

test("typed adaptive place and undo paths match backend routes", () => {
  assert.equal(
    projectViewAdaptivePath("ws 1", "proj/2", "wv-overview", "place"),
    "/v1/workspaces/ws%201/projects/proj%2F2/composition/views/wv-overview/adaptive/place",
  );
  assert.equal(
    projectViewAdaptivePath("ws 1", "proj/2", "wv-overview", "undo"),
    "/v1/workspaces/ws%201/projects/proj%2F2/composition/views/wv-overview/adaptive/undo",
  );
});
