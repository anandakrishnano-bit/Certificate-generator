import React, { useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { CmsInlineSpinner } from "./CmsLoader";

interface ReauthRequestPayload {
  actionLabel: string;
  requireMfa: boolean;
  resolve: (ok: boolean) => void;
}

type ReauthHandler = (req: ReauthRequestPayload) => void;
let activeHandler: ReauthHandler | null = null;

export function requestMaskedReauth(actionLabel: string, requireMfa: boolean): Promise<boolean> {
  return new Promise((resolve) => {
    if (!activeHandler) {
      resolve(false);
      return;
    }
    activeHandler({ actionLabel, requireMfa, resolve });
  });
}

export const ReauthModalHost: React.FC = () => {
  const [req, setReq] = useState<ReauthRequestPayload | null>(null);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  useEffect(() => {
    const handler: ReauthHandler = (next) => {
      setPassword("");
      setCode("");
      setErr("");
      setBusy(false);
      setReq((prev) => {
        if (prev) prev.resolve(false);
        return next;
      });
    };
    activeHandler = handler;
    return () => {
      if (activeHandler === handler) {
        activeHandler = null;
      }
    };
  }, []);

  if (!req) return null;

  const closeWith = (ok: boolean) => {
    const resolver = req.resolve;
    setReq(null);
    setPassword("");
    setCode("");
    setErr("");
    setBusy(false);
    resolver(ok);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!password) {
      setErr("Current password is required.");
      return;
    }
    const payload: Record<string, string> = { password };
    if (req.requireMfa) {
      const trimmed = code.trim();
      if (!trimmed) {
        setErr("Enter your 6-digit authenticator code or recovery code.");
        return;
      }
      if (trimmed.includes("-") || !/^\d{6}$/.test(trimmed)) {
        payload.backup_code = trimmed;
      } else {
        payload.totp_code = trimmed;
      }
    }
    setBusy(true);
    setErr("");
    try {
      await apiRequest("/api/auth/reauthenticate/", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      closeWith(true);
    } catch (ex: any) {
      setErr(ex?.message || "Re-authentication failed. Verify your password and code.");
      setBusy(false);
    }
  };

  return (
    <div
      className="modal d-block"
      tabIndex={-1}
      role="dialog"
      aria-modal="true"
      aria-labelledby="cms-reauth-title"
      style={{ backgroundColor: "rgba(15, 23, 42, 0.55)", zIndex: 2050 }}
    >
      <div className="modal-dialog modal-dialog-centered">
        <div className="modal-content rounded-0 border-0 shadow">
          <div className="cms-box-header">
            <span id="cms-reauth-title">Confirm Identity — Security Verification</span>
            <button
              type="button"
              className="btn-close btn-close-white"
              aria-label="Cancel verification"
              disabled={busy}
              onClick={() => closeWith(false)}
            />
          </div>
          <form onSubmit={handleSubmit}>
            <div className="modal-body p-3">
              <p className="small text-muted mb-3">
                Re-authentication is required before you <strong>{req.actionLabel}</strong>.
              </p>
              {err && (
                <div className="alert alert-danger py-2 rounded-0 small" role="alert">
                  {err}
                </div>
              )}
              <div className="mb-3">
                <label htmlFor="cms-reauth-password" className="form-label">
                  Current Password
                </label>
                <input
                  id="cms-reauth-password"
                  type="password"
                  className="form-control"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                  autoFocus
                />
              </div>
              {req.requireMfa && (
                <div className="mb-2">
                  <label htmlFor="cms-reauth-code" className="form-label">
                    6-Digit Authenticator Code or Recovery Code
                  </label>
                  <input
                    id="cms-reauth-code"
                    type="text"
                    className="form-control"
                    autoComplete="one-time-code"
                    placeholder="123456 or XXXX-XXXX"
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    required
                  />
                </div>
              )}
            </div>
            <div className="modal-footer py-2">
              <button
                type="button"
                className="btn btn-sm btn-outline-secondary cms-btn"
                disabled={busy}
                onClick={() => closeWith(false)}
              >
                Cancel
              </button>
              <button type="submit" className="btn btn-sm cms-btn cms-btn-primary" disabled={busy}>
                {busy ? <CmsInlineSpinner label="Verifying..." /> : "Verify & Continue"}
              </button>
            </div>
          </form>
        </div>
      </div>
    </div>
  );
};
