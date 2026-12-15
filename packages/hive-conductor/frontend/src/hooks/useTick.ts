import { useEffect, useState } from "react";

/** Wall-clock tick for lightweight polling UIs. */
export function useTick(ms: number): number {
  const [t, setT] = useState(0);
  useEffect(() => {
    const id = window.setInterval(() => setT((x) => x + 1), ms);
    return () => window.clearInterval(id);
  }, [ms]);
  return t;
}

/** Wall-clock "now" that refreshes every `ms`, for rendering wait ages
 * without reading the clock during render. */
export function useNow(ms: number): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), ms);
    return () => window.clearInterval(id);
  }, [ms]);
  return now;
}
