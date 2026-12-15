import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError } from "../lib/api";

/** Poll one canonical read. `fetcher` must be memoized by the caller (its
 * identity is the read's scope, e.g. the active Workspace); passing null
 * means "nothing to read yet". Only the newest request may commit, so a
 * slow answer for a previous Workspace never lands over the current one. A
 * failed refresh keeps the last good answer and reports the error beside it
 * rather than blanking the view. */
export function usePolledRead<T>(
  fetcher: (() => Promise<T>) | null,
  intervalMs: number,
): { data: T | null; error: string | null; loading: boolean; reload: () => void } {
  const [state, setState] = useState<{ data: T | null; error: string | null; loading: boolean }>({
    data: null,
    error: null,
    loading: true,
  });
  const generation = useRef(0);

  const run = useCallback(async () => {
    const g = ++generation.current;
    if (!fetcher) {
      setState({ data: null, error: null, loading: false });
      return;
    }
    try {
      const data = await fetcher();
      if (g !== generation.current) return;
      setState({ data, error: null, loading: false });
    } catch (e) {
      if (g !== generation.current) return;
      const message =
        e instanceof ApiError ? e.message : (e as Error)?.message || "Couldn't load.";
      setState((s) => ({ data: s.data, error: message, loading: false }));
    }
  }, [fetcher]);

  useEffect(() => {
    // First read on a timer tick (the repo's set-state-in-effect idiom);
    // a new scope starts from an empty, loading view.
    const first = setTimeout(() => {
      setState({ data: null, error: null, loading: true });
      void run();
    }, 0);
    const poll = setInterval(() => void run(), intervalMs);
    return () => {
      clearTimeout(first);
      clearInterval(poll);
      generation.current += 1;
    };
  }, [run, intervalMs]);

  return { ...state, reload: () => void run() };
}
