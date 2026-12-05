import { useCallback, useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

/** In-memory state that survives navigation between workspaces (cleared on page reload). */
export function useStash<T>(key: string, initial: T) {
  const qc = useQueryClient();
  const queryKey = ["stash", key];
  const { data } = useQuery({ queryKey, queryFn: () => initial, enabled: false, staleTime: Infinity, gcTime: Infinity, initialData: initial });
  const set = useCallback((next: T | ((prev: T) => T)) => {
    qc.setQueryData<T>(["stash", key], prev => (typeof next === "function" ? (next as (p: T) => T)(prev ?? initial) : next));
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [qc, key]);
  return [data as T, set] as const;
}

/** Seconds elapsed while `active` is true; used to reassure people during long model calls. */
export function useElapsed(active: boolean) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (!active) { setSeconds(0); return; }
    const t = setInterval(() => setSeconds(s => s + 1), 1000);
    return () => clearInterval(t);
  }, [active]);
  return seconds;
}
