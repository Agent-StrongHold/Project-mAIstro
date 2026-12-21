import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

// Execute the shipped transport, replacing only browser I/O boundaries. Drive
// queued worklet messages explicitly: disabled tracks alone still emit silence.
function harness(events = {}) {
  const frames = [];
  const track = { enabled: true, stopped: false, onended: null, stop() { this.stopped = true; } };
  const stream = { getAudioTracks: () => [track] };
  let grant;
  let loadModule = async () => {};
  const worklets = [];
  const contexts = [];
  const playbackSources = [];
  let now = 0;
  class AudioContext {
    sampleRate = 24000;
    closed = false;
    audioWorklet = { addModule: () => loadModule() };
    constructor() { contexts.push(this); }
    currentTime = 0;
    createMediaStreamSource() { return { connect() {} }; }
    createBuffer(_channels, length, rate) {
      return { duration: length / rate, copyToChannel() {} };
    }
    createBufferSource() {
      const source = {
        stopped: false, connect() {}, start() {},
        stop() { this.stopped = true; now += 3; },
      };
      playbackSources.push(source);
      return source;
    }
    close() { this.closed = true; }
  }
  class AudioWorkletNode {
    port = {};
    constructor() { worklets.push(this); }
    disconnect() {}
  }
  let socket;
  class WebSocket {
    static OPEN = 1;
    readyState = 1;
    constructor() { socket = this; queueMicrotask(() => this.onopen()); }
    send(frame) { frames.push(JSON.parse(frame)); }
    close() { this.readyState = 3; }
  }
  const source = readFileSync(new URL("../src/lib/voiceLiveTransport.ts", import.meta.url), "utf8");
  const compiled = ts.transpileModule(source, {
    compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 },
  }).outputText;
  const exports = {};
  vm.runInNewContext(compiled, {
    exports, WebSocket, AudioContext, AudioWorkletNode, queueMicrotask,
    navigator: { mediaDevices: { getUserMedia: () => new Promise(resolve => { grant = resolve; }) } },
    URL: { createObjectURL: () => "blob:test", revokeObjectURL() {} },
    Blob, btoa, atob, performance: { now: () => now },
  });
  const transport = new exports.OpenAICompatibleRealtimeTransport("wss://example.invalid", "ephemeral", events);
  return {
    transport, frames, track, worklets, contexts, playbackSources,
    advance: ms => { now += ms; },
    receive: (type, payload = {}) => socket.onmessage({ data: JSON.stringify({ type, ...payload }) }),
    grant: () => grant(stream),
    // The browser fires `ended` only for external loss (device gone), never
    // for stop() — so the fake does the same: only the test fires it.
    endTrack: () => track.onended?.(),
    delayModule: () => new Promise(resolve => { loadModule = () => new Promise(done => resolve(done)); }),
  };
}

test("mute blocks queued microphone frames until deliberate resume; end blocks them permanently", async () => {
  const h = harness();
  await h.transport.connect();
  const capture = h.transport.startCapture();
  h.grant();
  await capture;
  const deliver = () => h.worklets[0].port.onmessage({ data: new Float32Array([0.5, -0.5]) });
  const count = () => h.frames.filter(frame => frame.type === "input_audio_buffer.append").length;
  deliver();
  assert.equal(count(), 1, "capture must really send before mute");
  h.transport.setMuted(true);
  assert.equal(h.track.enabled, false);
  deliver();
  assert.equal(count(), 1, "even already queued worklet samples must not cross the wire");
  h.transport.setMuted(false);
  deliver();
  assert.equal(count(), 2);
  h.transport.close();
  deliver();
  assert.equal(count(), 2);
  assert.equal(h.track.stopped, true);
});

test("speech cancels an active reply once, never a nonexistent reply", async () => {
  const h = harness();
  await h.transport.connect();
  const speak = () => h.receive("input_audio_buffer.speech_started");
  const cancellations = () => h.frames.filter(frame => frame.type === "response.cancel").length;
  speak();
  assert.equal(cancellations(), 0, "no response exists on the first utterance");
  h.transport.speakReply("Workspace reply");
  h.receive("response.created");
  speak();
  assert.equal(cancellations(), 1);
  speak();
  assert.equal(cancellations(), 1, "do not cancel the same reply twice");
  h.transport.close();
});

test("interruption latency measures speech-event receipt through playback stop requests, not reply age", async () => {
  const measurements = [];
  const h = harness({ onSpeechStarted: latency => {
    measurements.push(latency);
    assert.ok(h.playbackSources.every(source => source.stopped), "report only after stopping queued playback");
  } });
  await h.transport.connect();
  const capture = h.transport.startCapture();
  h.grant();
  await capture;
  h.receive("input_audio_buffer.speech_started");
  assert.equal(measurements[0], undefined, "no latency without queued playback");
  h.transport.speakReply("Canonical reply");
  h.receive("response.created");
  const audio = btoa(String.fromCharCode(0, 0, 0, 0));
  h.receive("response.audio_delta", { delta: audio });
  h.receive("response.audio_delta", { delta: audio });
  assert.equal(h.playbackSources.length, 2, "exercise real playback scheduling");
  h.advance(5000);
  h.receive("input_audio_buffer.speech_started");
  assert.equal(measurements[1], 6, "two stop requests take 6ms, regardless of the 5s-old reply");
  h.receive("input_audio_buffer.speech_started");
  assert.equal(measurements[2], undefined, "already stopped playback has no second latency");
  h.transport.close();
});

test("end while permission is pending releases the late microphone without creating audio contexts", async () => {
  const h = harness();
  const capture = h.transport.startCapture();
  h.transport.close();
  h.grant();
  await capture;
  assert.equal(h.track.stopped, true);
  assert.equal(h.contexts.length, 0);
});

test("end during worklet loading never creates a late playback context or worklet", async () => {
  const h = harness();
  const modulePending = h.delayModule();
  const capture = h.transport.startCapture();
  h.grant();
  const finishModule = await modulePending;
  h.transport.close();
  finishModule();
  await capture;
  assert.equal(h.track.stopped, true);
  assert.equal(h.contexts.length, 1);
  assert.equal(h.contexts[0].closed, true);
  assert.equal(h.worklets.length, 0);
});

test("a microphone lost on its own (headset removal) is a default stop: reported once, nothing recorded before the loss crosses afterwards, and end never reports a loss", async () => {
  let captureEnded = 0;
  const h = harness({ onCaptureEnded: () => { captureEnded += 1; } });
  await h.transport.connect();
  const capture = h.transport.startCapture();
  h.grant();
  await capture;
  const count = () => h.frames.filter(frame => frame.type === "input_audio_buffer.append").length;
  const deliver = () => h.worklets[0].port.onmessage({ data: new Float32Array([0.5, -0.5]) });
  deliver();
  assert.equal(count(), 1, "capture must really send before the loss");
  // The device disappears. The handler has not run yet (the plate would
  // release), and still no pre-loss sample may cross the wire.
  h.endTrack();
  assert.equal(captureEnded, 1, "the loss must be reported exactly once");
  deliver();
  assert.equal(count(), 1, "a dead track must not keep streaming queued samples");
  // The plate releases: close() stops the track, which must not read as a
  // second loss, and a late `ended` racing the release is ignored.
  h.transport.close();
  assert.equal(h.track.stopped, true);
  h.endTrack();
  assert.equal(captureEnded, 1, "end must never be mistaken for a device loss");
});

test("ending a session never reports a microphone loss when the track had been healthy", async () => {
  let captureEnded = 0;
  const h = harness({ onCaptureEnded: () => { captureEnded += 1; } });
  await h.transport.connect();
  const capture = h.transport.startCapture();
  h.grant();
  await capture;
  h.transport.close();
  assert.equal(captureEnded, 0);
});
