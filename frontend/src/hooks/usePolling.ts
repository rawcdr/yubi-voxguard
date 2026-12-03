import { useCallback, useEffect, useRef, useState } from "react";

export interface PollingResult<T> {
  data: T | null;
  loading: boolean;
  refreshing: boolean;
  error: string | null;
  errorStatus: number | null;
  lastRefreshedAt: Date | null;
  refresh: () => Promise<void>;
}

export function usePolling<T>(
  fetcher: (signal: AbortSignal) => Promise<T>,
  intervalMs: number | null,
  deps: readonly unknown[] = [],
): PollingResult<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [refreshing, setRefreshing] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [errorStatus, setErrorStatus] = useState<number | null>(null);
  const [lastRefreshedAt, setLastRefreshedAt] = useState<Date | null>(null);

  const inFlightRef = useRef<AbortController | null>(null);
  const fetcherRef = useRef(fetcher);
  fetcherRef.current = fetcher;

  const execute = useCallback(async (isInitial: boolean) => {
    if (inFlightRef.current) {
      return;
    }
    const controller = new AbortController();
    inFlightRef.current = controller;
    if (isInitial) {
      setLoading(true);
    } else {
      setRefreshing(true);
    }
    try {
      const result = await fetcherRef.current(controller.signal);
      if (!controller.signal.aborted) {
        setData(result);
        setError(null);
        setErrorStatus(null);
        setLastRefreshedAt(new Date());
      }
    } catch (err: unknown) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      const message = err instanceof Error ? err.message : "Failed to load data";
      const status =
        typeof err === "object" && err !== null && "status" in err
          ? Number((err as { status: unknown }).status)
          : null;
      setError(message);
      setErrorStatus(status);
    } finally {
      inFlightRef.current = null;
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    inFlightRef.current?.abort();
    inFlightRef.current = null;
    void execute(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [execute, ...deps]);

  useEffect(() => {
    if (intervalMs === null || intervalMs <= 0) {
      return undefined;
    }
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void execute(false);
      }
    }, intervalMs);

    const onVisible = () => {
      if (document.visibilityState === "visible") {
        void execute(false);
      }
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [execute, intervalMs]);

  const refresh = useCallback(async () => {
    await execute(false);
  }, [execute]);

  return { data, loading, refreshing, error, errorStatus, lastRefreshedAt, refresh };
}
