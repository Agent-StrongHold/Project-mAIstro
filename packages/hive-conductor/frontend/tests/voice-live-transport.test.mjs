import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

// Execute the shipped transport, replacing only browser I/O boundaries. Drive
// queued worklet messages explicitly: disabled tracks alone still emit silence.
function harness() {
  const frames = [];
  const track = { enabled: true, stopped: false, stop() { this.stopped = true; } };
  const stream = { getAudioTracks: () => [track] };
  let grant;
  let loadModule = async () => {};
  const worklets = [];
  const contexts = [];
  class AudioContext {
    sampleRate = 24000;
    closed = false;
    audioWorklet = { addModule: () => loadModule() };
    constructor() { contexts.push(this); }
    createMediaStreamSource() { return { connect() {} }; }
    close() { this.closed = true; }
  }
  class AudioWorkletNode {
    port = {};
    constructor() { worklets.push(this); }
    disconnect() {}
  }
  class WebSocket {
    static OPEN = 1;
    readyState = 1;
    constructor() { queueMicrotask(() => this.onopen()); }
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
    Blob, btoa,
  });
  const transport = new exports.OpenAICompatibleRealtimeTransport("wss://example.invalid", "ephemeral", {});
  return {
    transport, frames, track, worklets, contexts,
    grant: () => grant(stream),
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
