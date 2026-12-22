import React, { useCallback, useEffect, useState } from "react";
import {
  detectCurrentPortal,
  getEnvironmentContext,
  ServerOfflineDetail,
  subscribeEnvironmentContext,
} from "../api/client";
import { CmsInlineSpinner } from "./CmsLoader";

interface ServerOfflineScreenProps {
  offlineInfo: ServerOfflineDetail;
  onRecovered: () => void;
}

export const ServerOfflineScreen: React.FC<ServerOfflineScreenProps> = ({
  offlineInfo,
  onRecovered,
}) => {
  const [envCtx, setEnvCtx] = useState(() => getEnvironmentContext());
  const [probing, setProbing] = useState(false);
  const [probeError, setProbeError] = useState("");
  const [secondsLeft, setSecondsLeft] = useState(5);

  useEffect(() => subscribeEnvironmentContext(setEnvCtx), []);

  const probeHealth = useCallback(async () => {
    setProbing(true);
    setProbeError("");
    try {
      const resp = await fetch("/api/health/", {
        credentials: "include",
        cache: "no-store",
        headers: { "X-CMS-Portal": detectCurrentPortal() },
      });
      if (resp.status === 502 || resp.status === 503 || resp.status === 504) {
        let detail = `Application gateway returned HTTP ${resp.status}.`;
        try {
          const data = await resp.json();
          if (resp.ok || (data && data.db_ok === true)) {
            onRecovered();
            return;
          }
          if (data?.detail) detail = data.detail;
        } catch {
          // gateway HTML/text error
        }
        setProbeError(detail);
        setSecondsLeft(5);
        return;
      }
      // Server responded (200 healthy or valid Django HTTP response) -> recover UI
      onRecovered();
    } catch {
      setProbeError("Server still unreachable. Confirm network connectivity and server status.");
      setSecondsLeft(5);
    } finally {
      setProbing(false);
    }
  }, [onRecovered]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setSecondsLeft((prev) => {
        if (prev <= 1) {
          probeHealth().catch(() => {});
          return 5;
        }
        return prev - 1;
      });
    }, 1000);
    return () => window.clearInterval(timer);
  }, [probeHealth]);

  return (
    <div className="cms-offline-screen" data-testid="server-offline-screen" role="alert" aria-live="assertive">
      <header className="cms-topbar">
        <div className="cms-brand">
          <span className="cms-brand-crest">
            <img
              src="/branding/college-crest.png"
              alt="Institution Crest"
              className="cms-brand-crest-img"
            />
          </span>
          <span>CMS</span>
        </div>
        <div className="cms-topbar-main">
          <span className="fw-semibold">Certificate Management System</span>
          {envCtx.isStaging && (
            <span className="cms-staging-pill" title="Non-production testing environment">
              {envCtx.label}
            </span>
          )}
        </div>
      </header>

      <div className="cms-offline-body">
        <div className="cms-offline-card">
          <div className="cms-offline-banner">
            <span className="cms-offline-dot" aria-hidden="true" />
            <span>SERVER OFFLINE / UNREACHABLE</span>
          </div>
          <div className="p-4">
            <h1 className="h5 fw-bold text-dark mb-2">
              Unable to reach the CMS Server
            </h1>
            <p className="text-muted mb-3">
              The application backend or network connection is currently unavailable. Any previously submitted
              applications, approvals, and generated certificates remain safely stored on the server.
            </p>

            <div className="cms-offline-details mb-3">
              <div>
                <strong>Status:</strong>{" "}
                {offlineInfo.status && offlineInfo.status > 0
                  ? `HTTP ${offlineInfo.status} Service Unavailable`
                  : "Network / Connection Refused"}
              </div>
              <div>
                <strong>Detected at:</strong> {offlineInfo.checkedAt}
              </div>
              <div className="mt-1 text-break">
                <strong>Details:</strong> {probeError || offlineInfo.message}
              </div>
            </div>

            <div className="d-flex flex-wrap gap-2 align-items-center">
              <button
                type="button"
                className="btn cms-btn cms-btn-primary"
                disabled={probing}
                onClick={probeHealth}
              >
                {probing ? <CmsInlineSpinner label="Checking Server..." /> : "Retry Connection Now"}
              </button>
              <button
                type="button"
                className="btn cms-btn btn-outline-secondary"
                onClick={() => window.location.reload()}
              >
                Reload Page
              </button>
              <span className="ms-auto small text-muted">
                Auto-retry in {secondsLeft}s
              </span>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
};
