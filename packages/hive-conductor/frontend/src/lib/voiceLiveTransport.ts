/** Native duplex audio transport for the latching live mode (#2810).
 *
 * Speaks an OpenAI-compatible realtime wire: JSON events over WebSocket,
 * PCM16 mono audio in and out, server-side voice-activity detection. The
 * connection is opened from the browser straight to the provider endpoint
 * using the *ephemeral, scoped* credential the server minted after policy
 * checks — the deployment's provider key never reaches the client, and
 * nothing here can admit a turn: finalized transcripts travel through the
 * canonical chat stream (`/v1/chat/stream`), exactly like typed text.
 *
 * Barge-in is required, not optional (#2810): the provider's
 * `input_audio_buffer.speech_started` event stops queued playback the moment
 * speech is heard, and a `response.cancel` is sent so the stale reply stops
 * being generated. Chained transcription + TTS is deliberately
 * unrepresentable here — this transport only ever speaks native duplex. */

export type VoiceLiveTransportEvents = {
  onOpen?: () => void;
  /** Provider heard speech while output was playing — barge-in now. */
  onSpeechStarted?: () => void;
  /** Display-only partial transcript. Never executed, never sent anywhere. */
  onPartialTranscript?: (text: string) => void;
  /** Final user transcript for this utterance; the only text that may be sent. */
  onFinalTranscript?: (text: string) => void;
  /** Assistant reply audio began after the queue had been idle. */
  onReplyStarted?: () => void;
  /** Assistant reply audio drained. */
  onReplyDone?: () => void;
  onClosed?: () => void;
  onError?: (message: string) => void;
};

export interface VoiceLiveTransport {
  connect(): Promise<void>;
  startCapture(): Promise<void>;
  /** Mute stops outgoing audio at the track, not merely the visualizer. */
  setMuted(muted: boolean): void;
  /** Stop queued playback and tell the provider to stop generating. */
  interrupt(): void;
  close(): void;
}

/** Seconds of reply audio actually scheduled since the transport opened —
 * the honest input for provider-usage telemetry (#2810 AC2). */
export interface UsageTracking {
  readonly playedSeconds: number;
}

const REALTIME_SAMPLE_RATE = 24000;

function bytesToBase64(bytes: Uint8Array): string {
  let binary = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

function base64ToFloat32(b64: string): Float32Array<ArrayBuffer> {
  const binary = atob(b64);
  const pcm = new Int16Array(binary.length / 2);
  for (let i = 0; i < pcm.length; i++) {
    pcm[i] =
      (binary.charCodeAt(2 * i) |
        (binary.charCodeAt(2 * i + 1) << 8)) <<
      0;
  }
  const out = new Float32Array(pcm.length);
  for (let i = 0; i < pcm.length; i++) out[i] = pcm[i] / 32768;
  return out;
}

/** Downsample one capture block to the realtime rate by linear interpolation. */
function downsampleTo(input: Float32Array, fromRate: number, toRate: number): Float32Array {
  if (fromRate === toRate) return input;
  const ratio = fromRate / toRate;
  const outLength = Math.max(1, Math.floor(input.length / ratio));
  const out = new Float32Array(outLength);
  for (let i = 0; i < outLength; i++) {
    const src = i * ratio;
    const low = Math.floor(src);
    const high = Math.min(low + 1, input.length - 1);
    const frac = src - low;
    out[i] = input[low] * (1 - frac) + input[high] * frac;
  }
  return out;
}

function float32ToPcm16Base64(samples: Float32Array): string {
  const pcm = new Int16Array(samples.length);
  for (let i = 0; i < samples.length; i++) {
    const clamped = Math.max(-1, Math.min(1, samples[i]));
    pcm[i] = Math.round(clamped * 32767);
  }
  return bytesToBase64(new Uint8Array(pcm.buffer));
}

const WORKLET_SOURCE = `
class CaptureWorklet extends AudioWorkletProcessor {
  constructor() {
    super();
    this._buffer = new Float32Array(2048);
    this._offset = 0;
  }
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel) {
      for (let i = 0; i < channel.length; i++) {
        this._buffer[this._offset++] = channel[i];
        if (this._offset === this._buffer.length) {
          this.port.postMessage(this._buffer.slice(0));
          this._offset = 0;
        }
      }
    }
    return true;
  }
}
registerProcessor("voice-live-capture", CaptureWorklet);
`;

export class OpenAICompatibleRealtimeTransport implements VoiceLiveTransport, UsageTracking {
  private ws: WebSocket | null = null;
  private captureCtx: AudioContext | null = null;
  private worklet: AudioWorkletNode | null = null;
  private stream: MediaStream | null = null;
  private playbackCtx: AudioContext | null = null;
  private playbackSources: Set<AudioBufferSourceNode> = new Set();
  private nextPlaybackTime = 0;
  private replyQueueBusy = false;
  private _playedSeconds = 0;
  private closed = false;

  constructor(
    private readonly endpoint: string,
    private readonly credential: string,
    private readonly events: VoiceLiveTransportEvents,
  ) {}

  get playedSeconds(): number {
    return this._playedSeconds;
  }

  connect(): Promise<void> {
    return new Promise((resolve, reject) => {
      let settled = false;
      // The browser cannot set Authorization headers on a WebSocket, so the
      // adapter carries the ephemeral credential in a subprotocol slot: it
      // never lands in a URL (which proxies and access logs keep), and the
      // provider side validates it before any session frame flows.
      const ws = new WebSocket(this.endpoint, ["openai.realtime.v1", this.credential]);
      this.ws = ws;
      const fail = (message: string) => {
        if (settled) return;
        settled = true;
        reject(new Error(message));
      };
      ws.onopen = () => {
        ws.send(
          JSON.stringify({
            type: "session.update",
            session: {
              type: "realtime",
              // Barge-in is a provider-side requirement (#2810): VAD runs on
              // the incoming audio so speech during output interrupts.
              turn_detection: { type: "server_vad" },
            },
          }),
        );
        settled = true;
        resolve();
      };
      ws.onerror = () => fail("live audio transport failed to connect");
      ws.onclose = () => {
        if (!settled) fail("live audio transport closed before connecting");
        else if (!this.closed) this.events.onClosed?.();
      };
      ws.onmessage = (evt) => this.onMessage(evt);
    });
  }

  private onMessage(evt: MessageEvent) {
    let data: { type?: string; delta?: string; transcript?: string; error?: { message?: string } };
    try {
      data = JSON.parse(String(evt.data));
    } catch {
      return; // non-JSON frame: not a protocol we speak, not an error to raise
    }
    switch (data.type) {
      case "input_audio_buffer.speech_started":
        // Barge-in: stop playback locally, cancel the in-flight reply.
        this.stopPlayback();
        this.events.onSpeechStarted?.();
        break;
      case "conversation.item.input_audio_transcription.delta":
        if (data.delta) this.events.onPartialTranscript?.(data.delta);
        break;
      case "conversation.item.input_audio_transcription.completed":
        if (data.transcript?.trim()) this.events.onFinalTranscript?.(data.transcript);
        break;
      case "response.audio_delta":
        if (data.delta) this.scheduleReplyAudio(data.delta);
        break;
      case "response.audio_done":
        this.events.onReplyDone?.();
        break;
      case "error":
        this.events.onError?.(data.error?.message || "live audio provider error");
        break;
      default:
        break;
    }
  }

  async startCapture(): Promise<void> {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true },
    });
    const ctx = new AudioContext({ sampleRate: REALTIME_SAMPLE_RATE });
    this.captureCtx = ctx;
    const workletUrl = URL.createObjectURL(
      new Blob([WORKLET_SOURCE], { type: "application/javascript" }),
    );
    try {
      await ctx.audioWorklet.addModule(workletUrl);
    } finally {
      URL.revokeObjectURL(workletUrl);
    }
    this.worklet = new AudioWorkletNode(ctx, "voice-live-capture");
    this.worklet.port.onmessage = (evt: MessageEvent<Float32Array>) => {
      if (this.closed || this.ws?.readyState !== WebSocket.OPEN) return;
      const resampled = downsampleTo(evt.data, ctx.sampleRate, REALTIME_SAMPLE_RATE);
      const audio = float32ToPcm16Base64(resampled);
      this.ws.send(JSON.stringify({ type: "input_audio_buffer.append", audio }));
    };
    const source = ctx.createMediaStreamSource(this.stream);
    source.connect(this.worklet);
    // The capture worklet must not reach the speakers: no output connection.
    this.playbackCtx = new AudioContext({ sampleRate: REALTIME_SAMPLE_RATE });
  }
  setMuted(muted: boolean): void {
    for (const track of this.stream?.getAudioTracks() ?? []) {
      track.enabled = !muted;
    }
  }

  interrupt(): void {
    this.stopPlayback();
    if (this.ws?.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify({ type: "response.cancel" }));
    }
  }

  private stopPlayback(): void {
    for (const source of this.playbackSources) {
      try {
        source.stop();
      } catch {
        // already finished; stopping a finished node throws in some browsers
      }
    }
    this.playbackSources.clear();
    if (this.playbackCtx) this.nextPlaybackTime = this.playbackCtx.currentTime;
    this.replyQueueBusy = false;
  }

  private scheduleReplyAudio(deltaBase64: string): void {
    const ctx = this.playbackCtx;
    if (!ctx || this.closed) return;
    if (this.playbackSources.size === 0 && !this.replyQueueBusy) {
      this.events.onReplyStarted?.();
    }
    this.replyQueueBusy = true;
    const samples = base64ToFloat32(deltaBase64);
    if (samples.length === 0) return;
    const buffer = ctx.createBuffer(1, samples.length, REALTIME_SAMPLE_RATE);
    buffer.copyToChannel(samples, 0);
    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(ctx.destination);
    const startAt = Math.max(this.nextPlaybackTime, ctx.currentTime + 0.02);
    source.start(startAt);
    this.nextPlaybackTime = startAt + buffer.duration;
    this._playedSeconds += buffer.duration;
    this.playbackSources.add(source);
    source.onended = () => {
      this.playbackSources.delete(source);
      if (this.playbackSources.size === 0) {
        this.replyQueueBusy = false;
        this.nextPlaybackTime = ctx.currentTime;
        this.events.onReplyDone?.();
      }
    };
  }

  close(): void {
    this.closed = true;
    this.stopPlayback();
    for (const track of this.stream?.getAudioTracks() ?? []) track.stop();
    this.stream = null;
    this.worklet?.disconnect();
    this.worklet = null;
    void this.captureCtx?.close();
    this.captureCtx = null;
    void this.playbackCtx?.close();
    this.playbackCtx = null;
    if (this.ws && this.ws.readyState <= WebSocket.OPEN) this.ws.close();
    this.ws = null;
  }
}

export function createVoiceLiveTransport(
  start: {
    provider: { name: string; endpoint: string | null; model: string; credential: string };
  },
  events: VoiceLiveTransportEvents,
): VoiceLiveTransport & UsageTracking {
  if (start.provider.name !== "openai-realtime") {
    throw new Error(`no native audio transport for provider ${start.provider.name}`);
  }
  const endpoint = start.provider.endpoint;
  if (!endpoint) throw new Error("provider manifest carried no realtime endpoint");
  return new OpenAICompatibleRealtimeTransport(
    endpoint,
    start.provider.credential,
    events,
  );
}
