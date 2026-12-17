import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

export type UserInvalidationEventType =
  | "profile.updated"
  | "session.invalidated"
  | "permissions.changed";

// eslint-disable-next-line react-refresh/only-export-components
export const USER_EVENT_TYPES: readonly UserInvalidationEventType[] = [
  "profile.updated",
  "session.invalidated",
  "permissions.changed",
];

export const EVENT_STREAM_URL = "/v1/events/stream";
export const INITIAL_RECONNECT_MS = 1_000;
export const MAX_RECONNECT_MS = 30_000;

export interface UserInvalidationEvent {
  event_type: UserInvalidationEventType;
  version: string;
  ts: number;
  detail?: Record<string, string>;
}

export type EventStreamListener = (event: UserInvalidationEvent) => void;

export interface EventSourceLike {
  onopen: ((ev: Event) => unknown) | null;
  onerror: ((ev: Event) => unknown) | null;
  addEventListener(type: string, listener: (event: MessageEvent) => void): void;
  removeEventListener(type: string, listener: (event: MessageEvent) => void): void;
  close(): void;
}

export interface VisibilityDocumentLike {
  readonly hidden: boolean;
  addEventListener(type: "visibilitychange", listener: () => void): void;
  removeEventListener(type: "visibilitychange", listener: () => void): void;
}

export interface EventStreamControllerOptions {
  url?: string;
  createEventSource?: (
    url: string,
    init: { withCredentials: boolean },
  ) => EventSourceLike;
  doc?: VisibilityDocumentLike;
  setTimeoutFn?: typeof globalThis.setTimeout;
  clearTimeoutFn?: typeof globalThis.clearTimeout;
  initialBackoffMs?: number;
  maxBackoffMs?: number;
}

export interface EventStreamController {
  start(): void;
  stop(): void;
  subscribe(eventType: UserInvalidationEventType, handler: EventStreamListener): () => void;
  isConnected(): boolean;
  subscriberCount(eventType?: UserInvalidationEventType): number;
}

/**
 * Capped exponential reconnect backoff: 1s -> 2s -> 4s -> 8s -> 16s -> 30s.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function computeReconnectBackoffMs(
  attempt: number,
  initialMs = INITIAL_RECONNECT_MS,
  maxMs = MAX_RECONNECT_MS,
): number {
  const safeAttempt = Math.max(0, Math.floor(Number.isFinite(attempt) ? attempt : 0));
  const safeInitial = Math.max(1, Number.isFinite(initialMs) ? initialMs : INITIAL_RECONNECT_MS);
  const safeMax = Math.max(safeInitial, Number.isFinite(maxMs) ? maxMs : MAX_RECONNECT_MS);
  return Math.min(safeMax, safeInitial * 2 ** safeAttempt);
}

function parseInvalidationPayload(
  eventType: UserInvalidationEventType,
  rawData: unknown,
): UserInvalidationEvent {
  if (typeof rawData === "string" && rawData.length > 0) {
    try {
      const parsed = JSON.parse(rawData) as Partial<UserInvalidationEvent>;
      if (parsed && typeof parsed === "object") {
        const detail: Record<string, string> = {};
        if (parsed.detail && typeof parsed.detail === "object") {
          for (const [k, v] of Object.entries(parsed.detail)) {
            if (typeof v === "string") {
              detail[k] = v;
            }
          }
        }
        return {
          event_type: eventType,
          version: typeof parsed.version === "string" ? parsed.version : "",
          ts: typeof parsed.ts === "number" && Number.isFinite(parsed.ts) ? parsed.ts : Date.now() / 1000,
          ...(Object.keys(detail).length > 0 ? { detail } : {}),
        };
      }
    } catch {
      // Malformed frame payload degrades safely to an empty version notice.
    }
  }
  return {
    event_type: eventType,
    version: "",
    ts: Date.now() / 1000,
  };
}

/**
 * Pure controller owning at most ONE shared EventSource per authenticated tab.
 *
 * - Reconnects with capped exponential backoff on error.
 * - Pauses reconnect timers while `document.hidden` is true.
 * - Reconnects immediately on `visibilitychange` when returning to visible.
 * - Fans out typed SSE frames to all local subscribers without duplicate sockets.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function createEventStreamController(
  options?: EventStreamControllerOptions,
): EventStreamController {
  const url = options?.url ?? EVENT_STREAM_URL;
  const initialBackoffMs = options?.initialBackoffMs ?? INITIAL_RECONNECT_MS;
  const maxBackoffMs = options?.maxBackoffMs ?? MAX_RECONNECT_MS;
  const setTimeoutFn = options?.setTimeoutFn ?? globalThis.setTimeout.bind(globalThis);
  const clearTimeoutFn = options?.clearTimeoutFn ?? globalThis.clearTimeout.bind(globalThis);
  const doc: VisibilityDocumentLike | undefined =
    options?.doc ?? (typeof document !== "undefined" ? document : undefined);
  const createEventSource =
    options?.createEventSource ??
    ((targetUrl: string, init: { withCredentials: boolean }): EventSourceLike =>
      new EventSource(targetUrl, init));

  const listeners = new Map<UserInvalidationEventType, Set<EventStreamListener>>();
  let active = false;
  let source: EventSourceLike | null = null;
  let reconnectTimer: ReturnType<typeof globalThis.setTimeout> | null = null;
  let reconnectAttempt = 0;
  let pendingVisibleReconnect = false;
  let visibilityAttached = false;

  const clearReconnectTimer = () => {
    if (reconnectTimer !== null) {
      clearTimeoutFn(reconnectTimer);
      reconnectTimer = null;
    }
  };

  const closeSource = () => {
    if (source !== null) {
      source.onopen = null;
      source.onerror = null;
      source.close();
      source = null;
    }
  };

  const emitToSubscribers = (eventType: UserInvalidationEventType, rawData: unknown) => {
    const bucket = listeners.get(eventType);
    if (!bucket || bucket.size === 0) return;
    const payload = parseInvalidationPayload(eventType, rawData);
    for (const handler of [...bucket]) {
      try {
        handler(payload);
      } catch {
        // One subscriber error must never break other subscribers on the shared stream.
      }
    }
  };

  const scheduleReconnect = () => {
    if (!active || source !== null || reconnectTimer !== null) return;
    if (doc?.hidden) {
      pendingVisibleReconnect = true;
      return;
    }
    const delayMs = computeReconnectBackoffMs(reconnectAttempt, initialBackoffMs, maxBackoffMs);
    reconnectAttempt += 1;
    reconnectTimer = setTimeoutFn(() => {
      reconnectTimer = null;
      connect();
    }, delayMs);
  };

  const connect = () => {
    if (!active || source !== null) return;
    if (doc?.hidden) {
      pendingVisibleReconnect = true;
      return;
    }
    if (!options?.createEventSource && typeof EventSource === "undefined") {
      return;
    }
    clearReconnectTimer();
    pendingVisibleReconnect = false;

    const es = createEventSource(url, { withCredentials: true });
    source = es;

    es.onopen = () => {
      if (source !== es) return;
      reconnectAttempt = 0;
    };

    es.onerror = () => {
      if (source !== es) return;
      closeSource();
      if (!active) return;
      scheduleReconnect();
    };

    for (const eventType of USER_EVENT_TYPES) {
      es.addEventListener(eventType, (ev) => {
        if (source !== es) return;
        emitToSubscribers(eventType, ev.data);
      });
    }
  };

  const onVisibilityChange = () => {
    if (!active || !doc) return;
    if (doc.hidden) {
      if (reconnectTimer !== null) {
        clearReconnectTimer();
        pendingVisibleReconnect = true;
      }
      return;
    }
    if (source === null && (pendingVisibleReconnect || reconnectTimer !== null)) {
      clearReconnectTimer();
      pendingVisibleReconnect = false;
      reconnectAttempt = 0;
      connect();
    }
  };

  return {
    start() {
      if (active) return;
      active = true;
      reconnectAttempt = 0;
      pendingVisibleReconnect = false;
      if (doc && !visibilityAttached) {
        doc.addEventListener("visibilitychange", onVisibilityChange);
        visibilityAttached = true;
      }
      connect();
    },

    stop() {
      if (!active && source === null && reconnectTimer === null) return;
      active = false;
      pendingVisibleReconnect = false;
      reconnectAttempt = 0;
      clearReconnectTimer();
      closeSource();
      if (doc && visibilityAttached) {
        doc.removeEventListener("visibilitychange", onVisibilityChange);
        visibilityAttached = false;
      }
    },

    subscribe(eventType: UserInvalidationEventType, handler: EventStreamListener): () => void {
      let bucket = listeners.get(eventType);
      if (!bucket) {
        bucket = new Set();
        listeners.set(eventType, bucket);
      }
      bucket.add(handler);
      return () => {
        const current = listeners.get(eventType);
        if (!current) return;
        current.delete(handler);
        if (current.size === 0) {
          listeners.delete(eventType);
        }
      };
    },

    isConnected(): boolean {
      return source !== null;
    },

    subscriberCount(eventType?: UserInvalidationEventType): number {
      if (eventType) {
        return listeners.get(eventType)?.size ?? 0;
      }
      let total = 0;
      for (const bucket of listeners.values()) {
        total += bucket.size;
      }
      return total;
    },
  };
}

type EventStreamContextValue = {
  subscribe: (eventType: UserInvalidationEventType, handler: EventStreamListener) => () => void;
  connected: boolean;
};

const EventStreamCtx = createContext<EventStreamContextValue | null>(null);

export function EventStreamProvider({
  enabled = true,
  children,
}: {
  enabled?: boolean;
  children: ReactNode;
}) {
  const [controller] = useState<EventStreamController>(() => createEventStreamController());
  const [connected, setConnected] = useState(false);

  useEffect(() => {
    if (!enabled) {
      controller.stop();
      return;
    }
    controller.start();
    const sync = () => setConnected(controller.isConnected());
    sync();
    const timer = globalThis.setInterval(sync, 2_000);
    return () => {
      globalThis.clearInterval(timer);
      controller.stop();
      setConnected(false);
    };
  }, [controller, enabled]);

  const value = useMemo<EventStreamContextValue>(
    () => ({
      subscribe: controller.subscribe,
      connected,
    }),
    [controller, connected],
  );

  return <EventStreamCtx.Provider value={value}>{children}</EventStreamCtx.Provider>;
}

/** Whether the tab's shared stream is connected; false outside `EventStreamProvider`. */
// eslint-disable-next-line react-refresh/only-export-components
export function useEventStreamConnected(): boolean {
  return useContext(EventStreamCtx)?.connected ?? false;
}

/**
 * Subscribe to a user-scoped SSE invalidation event on the tab's shared stream.
 * Safely degrades to a no-op if rendered outside `EventStreamProvider`.
 */
// eslint-disable-next-line react-refresh/only-export-components
export function useEventStreamSubscription(
  eventType: UserInvalidationEventType,
  handler: EventStreamListener,
): void {
  const ctx = useContext(EventStreamCtx);
  const handlerRef = useRef<EventStreamListener>(handler);

  useEffect(() => {
    handlerRef.current = handler;
  }, [handler]);

  useEffect(() => {
    if (!ctx) return;
    return ctx.subscribe(eventType, (event) => {
      handlerRef.current(event);
    });
  }, [ctx, eventType]);
}
