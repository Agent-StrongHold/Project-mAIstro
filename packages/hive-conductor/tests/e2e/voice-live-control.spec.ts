/**
 * The latching hands-free live control plate reports only what is real
 * (#2810).
 *
 * The plate's whole contract is state honesty: an unregistered provider means
 * an explicit "unavailable" and no fallback; capture starts only after the
 * consent sheet names provider, destination, retention, transcript policy,
 * metering and Project; one activation latches listening and the second ends;
 * a partial transcript is displayed and never sent; a finalized transcript
 * joins the same durable chat session and canonical Run as typed text; mute
 * and end release everything, including the provider transport. The browser's
 * mic is Chromium's fake media device; the provider boundary is intercepted
 * (a live provider is a deployment configuration, not a CI fixture); the
 * chat stream is fulfilled with the exact frame shape `routes/chat.py`
 * emits. The SPA's real wiring runs against those, with every control-plane
 * request recorded for the assertions.
 */

import { expect, test, type Page, type Route, type WebSocketRoute } from "@playwright/test";
import { loginAsPM, setupIfNeeded } from "./session";

test.describe.configure({ mode: "serial" });

// Chromium's fake media device is the preferred microphone source: silent,
// and no user gesture needed beyond the real Start click the consent sheet
// provides. It is also secure-context-gated: the compose harness serves the
// SPA over plain http on a non-localhost hostname, where neither
// `navigator.mediaDevices` nor AudioWorklet exists — see the beforeAll
// init script that shims exactly that boundary on insecure origins. On a
// secure origin (the local lane) the real fake-device mic and real WebAudio
// pipeline are exercised instead.
test.use({
  launchOptions: {
    args: ["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
  },
});

const WORKSPACE_ID = "ws-live-voice";
const CHAT_SESSION_ID = "chat-live-voice-1";
const RUN_ID = "run-voice-2810";
const PROVIDER_ENDPOINT = "wss://provider.example/v1/realtime";

const workspace = {
  id: WORKSPACE_ID,
  persona_template_id: "personal",
  name: "Live voice",
  theme_id: "default",
  voice_tone_override: null,
  members: [],
  tool_bindings: [],
  active: true,
};

const chatSession = {
  id: CHAT_SESSION_ID,
  user_id: "pm",
  workspace_id: WORKSPACE_ID,
  title: "Live voice chat",
  messages: [],
  created_at: "2026-12-12T00:00:00Z",
  updated_at: "2026-12-12T00:00:00Z",
};

function liveStart(liveSessionId: string) {
  return {
    live_session_id: liveSessionId,
    chat_session_id: CHAT_SESSION_ID,
    workspace_id: WORKSPACE_ID,
    project_id: null,
    provider_name: "openai-realtime",
    status: "connecting",
    end_reason: null,
    expires_at: "2026-12-12T00:10:00Z",
    remaining_seconds: 600,
    control_token: "control-" + "token-not-a-real-credential",
    provider: {
      name: "openai-realtime",
      endpoint: PROVIDER_ENDPOINT,
      model: "realtime-model",
      credential: "ephemeral-not-a-real-credential",
      credential_expires_at: null,
    },
  };
}

const MANIFEST = {
  provider: "openai-realtime",
  provider_display_name: "OpenAI-compatible realtime",
  model: "realtime-model",
  supports_barge_in: true,
  consent: {
    provider: "OpenAI-compatible realtime",
    kind: "native-duplex",
    destination: "Microphone audio streams to the provider while active.",
    retention: "Audio is not retained after the session ends.",
    transcript_policy: "Final transcripts only; partial transcripts never execute.",
    metering: "Provider audio usage is metered per completed task.",
  },
};

// Mutable per-test state the single route set reads. Registered once in
// beforeAll (routes accumulate otherwise); tests reset these.
let providerSocket: WebSocketRoute | null = null;
let providerFrames: { dir: string; data: unknown }[] = [];
let startBodies: Record<string, unknown>[] = [];
let eventCalls: { liveId: string; body: Record<string, unknown> }[] = [];
let deleteCalls: string[] = [];
let streamBodies: Record<string, unknown>[] = [];
let manifestConfigured = true;

let page: Page;

function base64Pcm(ms = 20): string {
  // One short silent PCM16 frame: enough to schedule a reply buffer.
  const samples = Math.floor((24000 * ms) / 1000);
  return Buffer.alloc(samples * 2).toString("base64");
}

function sentProviderTypes(): string[] {
  return providerFrames
    .filter((f) => f.dir === "out")
    .map((f) => (f.data as { type?: string }).type ?? "");
}

function eventOf(kind: string): { liveId: string; body: Record<string, unknown> } | undefined {
  return eventCalls.find((e) => e.body.kind === kind);
}

test.beforeAll(async ({ browser }) => {
  const context = await browser.newContext({
    baseURL: test.info().project.use.baseURL,
    permissions: ["microphone"],
  });
  await context.addInitScript(() => {
    window.localStorage.setItem("hive_onboarded", "1");
  });
  await context.addInitScript(() => {
    if (typeof navigator.mediaDevices?.getUserMedia === "function") return;
    // Insecure harness origin: getUserMedia and AudioWorklet are
    // secure-context-only (and --unsafely-treat-insecure-origin-as-secure has
    // no effect in this Chromium build, verified firsthand), so the test
    // browser shims the audio layer at the same boundary this spec already
    // intercepts (control-plane routes, provider WebSocket). The silent
    // stream stands in for the fake media device, and the AudioContext
    // surface the transport touches is stubbed with the same shapes — only
    // the audio I/O is shimmed. Everything downstream of those boundaries
    // (transport state machine, WS framing, VAD/barge-in handling, mute/end,
    // control-plane calls) is the product code under test. On a secure
    // origin (the local lane) none of this runs: the real fake-device mic
    // and real WebAudio pipeline are exercised.
    const zero = new AudioContext();
    const dest = zero.createMediaStreamDestination();
    const osc = zero.createOscillator();
    const mute = zero.createGain();
    mute.gain.value = 0;
    osc.connect(mute);
    mute.connect(dest);
    osc.start();
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: async () => dest.stream },
      configurable: true,
    });
    class FakePort {
      onmessage: ((evt: unknown) => void) | null = null;
      postMessage(): void {}
    }
    class FakeAudioNode {
      port = new FakePort();
      connect(): FakeAudioNode {
        return this;
      }
      disconnect(): void {}
    }
    class FakeBufferSource extends FakeAudioNode {
      buffer: unknown = null;
      onended: (() => void) | null = null;
      start(): void {}
      stop(): void {}
    }
    class FakeBuffer {
      numberOfChannels: number;
      length: number;
      sampleRate: number;
      duration: number;
      constructor(channels: number, length: number, sampleRate: number) {
        this.numberOfChannels = channels;
        this.length = length;
        this.sampleRate = sampleRate;
        this.duration = length / sampleRate;
      }
      copyToChannel(): void {}
    }
    class FakeAudioContext {
      sampleRate: number;
      currentTime = 0;
      destination = new FakeAudioNode();
      constructor(options?: { sampleRate?: number }) {
        this.sampleRate = options?.sampleRate ?? 48000;
      }
      get audioWorklet() {
        return { addModule: async () => undefined };
      }
      createBuffer(channels: number, length: number, sampleRate: number) {
        return new FakeBuffer(channels, length, sampleRate);
      }
      createBufferSource() {
        return new FakeBufferSource();
      }
      createMediaStreamSource() {
        return new FakeAudioNode();
      }
      close(): void {}
    }
    Object.defineProperty(window, "AudioContext", {
      value: FakeAudioContext,
      configurable: true,
    });
    Object.defineProperty(window, "AudioWorkletNode", {
      value: FakeAudioNode,
      configurable: true,
    });
  });
  page = await context.newPage();
  await setupIfNeeded(page);
  await loginAsPM(page);

  await page.route(/\/v1\/workspaces(\?.*)?$/, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([workspace]),
    });
  });
  await page.route(/\/v1\/chat\/sessions(\?.*)?$/, async (route: Route) => {
    const method = route.request().method();
    if (method === "GET") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify([]),
      });
      return;
    }
    if (method === "POST") {
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify(chatSession),
      });
      return;
    }
    await route.fallback();
  });
  await page.route("**/v1/settings/models", async (route) => {
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify([{ id: "test-model" }]),
    });
  });
  // The canonical chat stream: one `done` frame carrying the canonical Run
  // id, exactly what routes/chat.py's `_done_event_data` emits.
  await page.route("**/v1/chat/stream", async (route) => {
    streamBodies.push(route.request().postDataJSON() as Record<string, unknown>);
    const body = `data: ${JSON.stringify({ type: "done", content: "A reply for the spoken turn.", run_id: RUN_ID })}\n\n`;
    await route.fulfill({ status: 200, contentType: "text/event-stream", body });
  });
  await page.route("**/v1/voice/live/manifest", async (route) => {
    if (!manifestConfigured) {
      await route.fulfill({
        status: 409,
        contentType: "application/json",
        body: JSON.stringify({
          detail: "native audio live mode is not configured on this deployment",
        }),
      });
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(MANIFEST),
    });
  });
  await page.route(/\/v1\/voice\/live\/sessions$/, async (route) => {
    startBodies.push(route.request().postDataJSON() as Record<string, unknown>);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(liveStart(`live-${startBodies.length}-2810`)),
    });
  });
  await page.route(/\/v1\/voice\/live\/sessions\/[^/]+\/events$/, async (route) => {
    const liveId = (route.request().url().match(/sessions\/([^/]+)\/events/) ?? [])[1] ?? "";
    eventCalls.push({ liveId, body: route.request().postDataJSON() as Record<string, unknown> });
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ live_session_id: liveId, status: "active", end_reason: null }),
    });
  });
  await page.route(/\/v1\/voice\/live\/sessions\/[^/]+$/, async (route) => {
    if (route.request().method() !== "DELETE") return route.fallback();
    const liveId = (route.request().url().match(/sessions\/([^/]+)$/) ?? [])[1] ?? "";
    deleteCalls.push(liveId);
    await route.fulfill({ status: 204 });
  });
  await page.routeWebSocket(
    new RegExp(PROVIDER_ENDPOINT.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")),
    (ws) => {
      providerSocket = ws;
      providerFrames = [];
      ws.onMessage((data) => {
        providerFrames.push({ dir: "out", data: JSON.parse(String(data)) });
      });
      ws.onClose(() => {
        // The close event of a previous session's socket can arrive after the
        // next session's socket was assigned (End + re-latch); a stale close
        // must not null the newer socket, or `speak` silently no-ops.
        if (providerSocket === ws) providerSocket = null;
      });
    },
  );
});

test.beforeEach(() => {
  providerFrames = [];
  startBodies = [];
  eventCalls = [];
  deleteCalls = [];
  streamBodies = [];
  manifestConfigured = true;
});

async function openChat() {
  await page.goto("/chat");
  await expect(page.getByTestId("voice-live-toggle")).toBeVisible();
}

async function startLive() {
  await page.getByTestId("voice-live-toggle").click();
  const dialog = page.getByRole("dialog", { name: "Hands-free live voice" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Start live voice" }).click();
  await expect(page.getByTestId("voice-live-toggle")).toHaveText(/Listening · Live ON/);
}

test("an unregistered provider answers as explicitly unavailable, never a fallback", async () => {
  manifestConfigured = false;
  await openChat();
  await page.getByTestId("voice-live-toggle").click();
  await expect(page.getByTestId("voice-live-alert")).toContainText("unavailable");
  await expect(page.getByTestId("voice-live-alert")).toContainText("not configured");
  // The consent sheet never opened and no session was requested: a mode that
  // does not exist cannot half-start.
  await expect(page.getByRole("dialog", { name: "Hands-free live voice" })).toHaveCount(0);
  expect(startBodies).toHaveLength(0);
  // The plate is back to Off, honestly.
  await expect(page.getByTestId("voice-live-toggle")).toHaveText(/Live/);
  await expect(page.getByTestId("voice-live-toggle")).toHaveAttribute("aria-pressed", "false");
});

test("capture starts only after the consent sheet names everything, and a cancel starts nothing", async () => {
  await openChat();
  await page.getByTestId("voice-live-toggle").click();
  const dialog = page.getByRole("dialog", { name: "Hands-free live voice" });
  await expect(dialog).toBeVisible();
  // The sheet names provider, destination, retention, transcript policy,
  // metering and the active Project (#2810).
  await expect(dialog).toContainText(MANIFEST.consent.provider);
  await expect(dialog).toContainText("Audio destination");
  await expect(dialog).toContainText(MANIFEST.consent.destination);
  await expect(dialog).toContainText(MANIFEST.consent.retention);
  await expect(dialog).toContainText(MANIFEST.consent.transcript_policy);
  await expect(dialog).toContainText(MANIFEST.consent.metering);
  await expect(dialog).toContainText("No Project selected");
  await dialog.getByRole("button", { name: "Cancel" }).click();
  await expect(dialog).toHaveCount(0);
  expect(startBodies).toHaveLength(0);
  // Re-opening and affirming is the only path to a start request, and the
  // request binds the durable chat session and Workspace it was opened on.
  await page.getByTestId("voice-live-toggle").click();
  const reopened = page.getByRole("dialog", { name: "Hands-free live voice" });
  await reopened.getByRole("button", { name: "Start live voice" }).click();
  await expect(page.getByTestId("voice-live-toggle")).toHaveText(/Listening · Live ON/);
  expect(startBodies).toHaveLength(1);
  expect(startBodies[0]).toMatchObject({
    chat_session_id: CHAT_SESSION_ID,
    workspace_id: WORKSPACE_ID,
    consent: {
      provider: "openai-realtime",
      acknowledges_destination: true,
      acknowledges_retention: true,
      acknowledges_transcript_policy: true,
      acknowledges_metering: true,
    },
  });
  expect(eventOf("listening"), "the server is told listening began").toBeTruthy();
});

test("one activation latches, a partial transcript is never sent, a finalized one joins the canonical Run, and the second activation ends", async () => {
  await openChat();
  await startLive();
  const toggle = page.getByTestId("voice-live-toggle");
  // The latched control is a pressed toggle with a persistent glyph + text.
  await expect(toggle).toHaveAttribute("aria-pressed", "true");
  await expect(toggle).toContainText("Listening · Live ON");
  await expect(page.getByTestId("voice-live-mute")).toBeVisible();
  await expect(page.getByTestId("voice-live-end")).toBeVisible();
  // The provider transport opened duplex with server VAD first: barge-in is
  // required, not optional (#2810).
  expect(sentProviderTypes()[0]).toBe("session.update");
  expect(JSON.stringify(providerFrames[0].data)).toContain("server_vad");

  // A partial transcript is display-only.
  providerSocket?.send(
    JSON.stringify({
      type: "conversation.item.input_audio_transcription.delta",
      delta: "turn on the kit",
    }),
  );
  await expect(page.getByTestId("voice-live-partial")).toContainText("Hearing (not sent)");
  expect(streamBodies).toHaveLength(0);

  // The final transcript joins the same durable chat session through the
  // same stream typed text uses.
  providerSocket?.send(
    JSON.stringify({
      type: "conversation.item.input_audio_transcription.completed",
      transcript: "turn on the kitchen light",
    }),
  );
  await expect(page.getByTestId("voice-live-partial")).toHaveCount(0);
  await expect
    .poll(() => streamBodies.length, { timeout: 5000 })
    .toBe(1);
  expect(streamBodies[0]).toMatchObject({
    workspace_id: WORKSPACE_ID,
    session_id: CHAT_SESSION_ID,
  });
  await expect
    .poll(() => eventCalls.some((e) => e.body.kind === "turn_committed"), { timeout: 5000 })
    .toBe(true);
  const committed = eventOf("turn_committed");
  // Events carry { kind, payload }; the Run linkage lives in the payload.
  expect((committed?.body.payload as Record<string, unknown> | undefined)?.run_id).toBe(RUN_ID);

  // Reply audio: the canonical read-back contract (#2810 review) means the
  // persisted reply text was handed to the provider via speakReply —
  // conversation.item.create + response.create — and only a self-initiated
  // response's audio is ever played. The mock answers that response.create
  // the way the real provider would, then streams its audio; the plate
  // switches to Speaking, then speech barge-ins it.
  await expect
    .poll(() => sentProviderTypes().includes("response.create"), { timeout: 5000 })
    .toBe(true);
  providerSocket?.send(JSON.stringify({ type: "response.created" }));
  // Keep output queued while Playwright observes the plate, rather than
  // depending on catching a transient 20ms buffer before it drains.
  providerSocket?.send(JSON.stringify({ type: "response.audio_delta", delta: base64Pcm(10000) }));
  await expect(toggle).toHaveText(/Speaking · interrupt/);
  providerSocket?.send(JSON.stringify({ type: "input_audio_buffer.speech_started" }));
  await expect(toggle).toHaveText(/Listening · Live ON/);
  await expect
    .poll(() => eventCalls.some((e) => e.body.kind === "interrupted"), { timeout: 5000 })
    .toBe(true);
  const interrupted = eventOf("interrupted");
  const interruptedPayload = (interrupted?.body.payload as Record<string, unknown> | undefined) ?? {};
  expect(Number(interruptedPayload.latency_ms ?? -1)).toBeGreaterThanOrEqual(0);
  expect(interruptedPayload.measurement_boundary).toBe("provider_speech_event_to_playback_stop_requests");

  // One activation latches; the second ends.
  await toggle.click();
  await expect(toggle).toHaveText(/Live/);
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("voice-live-mute")).toHaveCount(0);
  await expect.poll(() => deleteCalls.length, { timeout: 5000 }).toBe(1);
  expect(eventOf("ended")).toBeTruthy();
  // Release closed the provider transport, not just the visual state.
  expect(providerSocket).toBeNull();
});

test("a reply settling after re-latch stays in chat but not in the new audio session", async () => {
  await openChat();
  await startLive();
  let pending: Route | undefined;
  await page.route("**/v1/chat/stream", (route) => { pending = route; }, { times: 1 });
  const speak = (transcript: string) => providerSocket?.send(JSON.stringify({
    type: "conversation.item.input_audio_transcription.completed", transcript,
  }));
  speak("first session question");
  await expect.poll(() => Boolean(pending)).toBe(true);
  await page.getByTestId("voice-live-end").click();
  await expect.poll(() => deleteCalls.length).toBe(1);
  await startLive();
  const content = "Reply belonging to the ended session.";
  await pending!.fulfill({ status: 200, contentType: "text/event-stream",
    body: `data: ${JSON.stringify({ type: "done", content, run_id: "old-run" })}\n\n`,
  });
  await expect(page.getByText(content, { exact: true })).toBeVisible();
  speak("second session question");
  await expect.poll(() => eventCalls.some(e => e.body.kind === "turn_committed" &&
    (e.body.payload as { run_id: string }).run_id === RUN_ID)).toBe(true);
  expect(eventCalls.filter(e => e.body.kind === "turn_committed")).toHaveLength(1);
  expect(JSON.stringify(providerFrames)).not.toContain(content);
  await page.getByTestId("voice-live-end").click();
});

test("mute stops the outgoing audio, and rapid double clicks never orphan the mic", async () => {
  await openChat();
  await startLive();
  const toggle = page.getByTestId("voice-live-toggle");
  const mute = page.getByTestId("voice-live-mute");

  await mute.click();
  await expect(toggle).toHaveText(/Muted · Resume/);
  await expect(mute).toHaveAttribute("aria-pressed", "true");
  await expect.poll(() => eventCalls.some((e) => e.body.kind === "muted"), { timeout: 5000 }).toBe(true);

  await mute.click();
  await expect(toggle).toHaveText(/Listening · Live ON/);
  await expect.poll(() => eventCalls.some((e) => e.body.kind === "resumed"), { timeout: 5000 }).toBe(true);

  // Rapid toggling (#2810): the first press ends (release, second activation
  // rule), and the next press is a deliberate restart that must re-ask —
  // never a silent rotation of the latched credential. (The presses are
  // separated so the consent dialog's inert backdrop cannot swallow the
  // second one, which is the same answer a real double click gets: end,
  // then ask again.)
  await toggle.click();
  await expect(toggle).toHaveText(/Live/);
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await toggle.click();
  const dialog = page.getByRole("dialog", { name: "Hands-free live voice" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  // Exactly one start happened (the one from startLive); ending released the
  // session for the chat session and restarting asked for consent again.
  expect(startBodies).toHaveLength(1);
  expect(eventOf("ended")).toBeTruthy();
  await expect(page.getByTestId("voice-live-toggle")).toHaveText(/Live/);
});

test("a microphone lost on its own (headset removal) is a default stop that says so; restart is deliberate", async () => {
  await openChat();
  // Swap the silent fake device for a plain fake stream whose track can be
  // ended externally — the one thing a real MediaStream will not do on cue.
  // A browser never fires `ended` for stop(), so neither does the fake: only
  // the test fires it, standing in for the device disappearing. On this
  // secure origin the beforeAll keeps the real AudioContext (see above),
  // which rejects a non-MediaStream, so the audio layer is stubbed here at
  // the same boundary the insecure-origin path already stubs it; only audio
  // I/O is shimmed, the transport and plate are the product code.
  await page.evaluate(() => {
    const track = {
      enabled: true,
      stopped: false,
      onended: null as (() => void) | null,
      stop() {
        this.stopped = true;
      },
    };
    class FakeNode {
      port = { onmessage: null as ((evt: unknown) => void) | null };
      connect(): FakeNode {
        return this;
      }
      disconnect(): void {}
    }
    class FakeCtx {
      sampleRate = 24000;
      currentTime = 0;
      destination = new FakeNode();
      get audioWorklet() {
        return { addModule: async () => undefined };
      }
      createMediaStreamSource() {
        return new FakeNode();
      }
      createBuffer() {
        return {};
      }
      createBufferSource() {
        return new FakeNode();
      }
      close(): void {}
    }
    (window as unknown as { __liveTrack: typeof track }).__liveTrack = track;
    Object.defineProperty(window, "AudioContext", { value: FakeCtx, configurable: true });
    Object.defineProperty(window, "AudioWorkletNode", { value: FakeNode, configurable: true });
    Object.defineProperty(navigator, "mediaDevices", {
      value: { getUserMedia: async () => ({ getAudioTracks: () => [track] }) },
      configurable: true,
    });
  });
  await startLive();
  const toggle = page.getByTestId("voice-live-toggle");
  await expect(toggle).toHaveAttribute("aria-pressed", "true");

  // The device disappears (headset unplugged, the OS or another app took it).
  await page.evaluate(() => {
    const track = (window as unknown as { __liveTrack: { onended: (() => void) | null } }).__liveTrack;
    track.onended?.();
  });
  // Default stop (#2810): the plate is Off, says why, and nothing is latched
  // over a dead microphone. Telemetry is the terminal `disconnected` kind —
  // not `ended`, so no DELETE — and the provider transport is released.
  await expect(toggle).toHaveText("Live");
  await expect(toggle).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("voice-live-mute")).toHaveCount(0);
  await expect(page.getByTestId("voice-live-alert")).toContainText("microphone was lost");
  await expect.poll(() => eventOf("disconnected"), { timeout: 5000 }).toBeTruthy();
  expect(eventOf("ended")).toBeFalsy();
  expect(deleteCalls).toHaveLength(0);
  await expect.poll(() => providerSocket === null, { timeout: 5000 }).toBe(true);
  expect(
    await page.evaluate(
      () => (window as unknown as { __liveTrack: { stopped: boolean } }).__liveTrack.stopped,
    ),
  ).toBe(true);

  // Deliberate restart only: the next press re-asks for consent; it never
  // re-captures unasked (which could grab a different device).
  await toggle.click();
  const dialog = page.getByRole("dialog", { name: "Hands-free live voice" });
  await expect(dialog).toBeVisible();
  await dialog.getByRole("button", { name: "Cancel" }).click();
  expect(startBodies).toHaveLength(1);
  await expect(page.getByTestId("voice-live-toggle")).toHaveText("Live");
});
