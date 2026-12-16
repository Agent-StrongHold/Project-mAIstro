import { useEffect, useRef } from "react";

export interface VisibilityDocument {
  readonly hidden: boolean;
  addEventListener(type: "visibilitychange", listener: () => void): void;
  removeEventListener(type: "visibilitychange", listener: () => void): void;
}

export interface VisibilityIntervalEnv {
  doc?: VisibilityDocument;
  setIntervalFn?: typeof setInterval;
  clearIntervalFn?: typeof clearInterval;
}

export type UseVisibilityIntervalOptions = {
  /** Whether polling is enabled. Defaults to true. */
  enabled?: boolean;
};

/**
 * Schedule a repeating callback that pauses whenever `document.hidden` is true
 * and performs one immediate catch-up call when the tab returns from hidden to
 * visible. Returns a cleanup function that cancels the timer and listener.
 */
export function subscribeVisibilityInterval(
  callback: () => void | Promise<void>,
  intervalMs: number,
  env?: VisibilityIntervalEnv,
): () => void {
  if (!Number.isFinite(intervalMs) || intervalMs <= 0) {
    return () => {};
  }

  const doc: VisibilityDocument | undefined =
    env?.doc ?? (typeof document !== "undefined" ? document : undefined);
  const setIntervalFn =
    env?.setIntervalFn ?? ((fn: () => void, ms?: number) => globalThis.setInterval(fn, ms));
  const clearIntervalFn =
    env?.clearIntervalFn ?? ((id: ReturnType<typeof setInterval>) => globalThis.clearInterval(id));

  let timerId: ReturnType<typeof setInterval> | null = null;
  let wasHidden = doc ? doc.hidden : false;
  let disposed = false;

  const stopTimer = () => {
    if (timerId !== null) {
      clearIntervalFn(timerId);
      timerId = null;
    }
  };

  const startTimer = () => {
    if (disposed || timerId !== null) return;
    timerId = setIntervalFn(() => {
      if (disposed) return;
      if (doc?.hidden) {
        wasHidden = true;
        stopTimer();
        return;
      }
      void callback();
    }, intervalMs);
  };

  const onVisibilityChange = () => {
    if (disposed || !doc) return;
    if (doc.hidden) {
      wasHidden = true;
      stopTimer();
      return;
    }
    if (wasHidden) {
      wasHidden = false;
      startTimer();
      void callback();
      return;
    }
    if (timerId === null) {
      startTimer();
    }
  };

  if (!doc?.hidden) {
    startTimer();
  }
  doc?.addEventListener("visibilitychange", onVisibilityChange);

  return () => {
    disposed = true;
    stopTimer();
    doc?.removeEventListener("visibilitychange", onVisibilityChange);
  };
}

/**
 * React hook wrapping `subscribeVisibilityInterval`.
 *
 * Pauses background polling while the browser tab is hidden and triggers a
 * single catch-up call when the tab transitions back from hidden to visible.
 */
export function useVisibilityInterval(
  callback: () => void | Promise<void>,
  intervalMs: number,
  options?: UseVisibilityIntervalOptions,
): void {
  const enabled = options?.enabled ?? true;
  const callbackRef = useRef(callback);

  useEffect(() => {
    callbackRef.current = callback;
  }, [callback]);

  useEffect(() => {
    if (!enabled) return;
    return subscribeVisibilityInterval(() => callbackRef.current(), intervalMs);
  }, [enabled, intervalMs]);
}
