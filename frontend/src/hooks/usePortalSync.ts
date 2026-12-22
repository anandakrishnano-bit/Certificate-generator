import { useCallback, useEffect, useRef, useState } from "react";
import { apiRequest } from "../api/client";

export interface PulseState {
  server_time: string;
  role: string;
  latest_request_ts: string;
  unread_notifications: number;
  active_jobs?: number;
  open_incidents?: number;
  latest_job_ts?: string;
  cert_config_sig?: string;
}

function readTabFromHash(allowedKeys: string[], defaultTab: string): string {
  const hash = window.location.hash.replace(/^#/, "");
  const params = new URLSearchParams(hash);
  const tab = params.get("tab") || hash;
  return allowedKeys.includes(tab) ? tab : defaultTab;
}

/**
 * Coordinates hash-persisted tab navigation, AbortController request cancellation,
 * stale-response rejection, and lightweight /api/events/pulse/ real-time synchronization.
 */
export function usePortalSync(
  allowedKeys: string[],
  defaultTab: string,
  onSyncTab: (tab: string, signal: AbortSignal, silent?: boolean) => Promise<void>
) {
  const [activeNav, setActiveNavState] = useState<string>(() => readTabFromHash(allowedKeys, defaultTab));
  const [pulse, setPulse] = useState<PulseState | null>(null);
  const [lastSyncedAt, setLastSyncedAt] = useState<string>("");

  const controllerRef = useRef<AbortController | null>(null);
  const seqRef = useRef(0);
  const lastPulseRef = useRef<string>("");
  const lastFetchMsRef = useRef(0);
  const onSyncRef = useRef(onSyncTab);
  onSyncRef.current = onSyncTab;

  const triggerSync = useCallback(async (tab: string, silent = false) => {
    controllerRef.current?.abort();
    const ctrl = new AbortController();
    controllerRef.current = ctrl;
    const seq = ++seqRef.current;
    lastFetchMsRef.current = Date.now();
    try {
      await onSyncRef.current(tab, ctrl.signal, silent);
      if (seq === seqRef.current && !ctrl.signal.aborted) {
        setLastSyncedAt(new Date().toLocaleTimeString());
      }
    } catch (err: any) {
      if (err?.isAborted || err?.name === "AbortError" || seq !== seqRef.current) {
        return;
      }
      throw err;
    }
  }, []);

  const setActiveNav = useCallback(
    (tab: string) => {
      if (!allowedKeys.includes(tab)) return;
      setActiveNavState(tab);
      const nextHash = `#tab=${encodeURIComponent(tab)}`;
      if (window.location.hash !== nextHash) {
        window.history.replaceState(null, "", nextHash);
      }
      triggerSync(tab, false).catch(() => {});
    },
    [allowedKeys, triggerSync]
  );

  // Restore tab on back/forward hash changes
  useEffect(() => {
    const onHash = () => {
      const next = readTabFromHash(allowedKeys, defaultTab);
      setActiveNavState(next);
      triggerSync(next, false).catch(() => {});
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, [allowedKeys, defaultTab, triggerSync]);

  // Initial load & cleanup abort on unmount
  useEffect(() => {
    triggerSync(activeNav, false).catch(() => {});
    return () => controllerRef.current?.abort();
  }, []);

  // Revalidate on window focus / visibility when >= 3s old
  useEffect(() => {
    const onFocus = () => {
      if (document.visibilityState === "visible" && Date.now() - lastFetchMsRef.current >= 3000) {
        triggerSync(activeNav, true).catch(() => {});
      }
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    return () => {
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
    };
  }, [activeNav, triggerSync]);

  // Lightweight 8s delta pulse check when page is visible
  useEffect(() => {
    let alive = true;
    const pollPulse = async () => {
      if (document.visibilityState !== "visible") return;
      try {
        const next = await apiRequest<PulseState>("/api/events/pulse/", {
          silentBackground: true,
        });
        if (!alive) return;
        setPulse(next);
        const signature = JSON.stringify([
          next.latest_request_ts,
          next.unread_notifications,
          next.active_jobs ?? 0,
          next.open_incidents ?? 0,
          next.latest_job_ts ?? "",
          next.cert_config_sig ?? "",
        ]);
        if (lastPulseRef.current && lastPulseRef.current !== signature) {
          triggerSync(activeNav, true).catch(() => {});
        }
        lastPulseRef.current = signature;
      } catch {
        // Silent retry on next interval; user actions retain full error feedback
      }
    };
    pollPulse();
    const timer = window.setInterval(pollPulse, 8000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [activeNav, triggerSync]);

  return {
    activeNav,
    setActiveNav,
    pulse,
    lastSyncedAt,
    refreshNow: (silent = false) => triggerSync(activeNav, silent),
  };
}
