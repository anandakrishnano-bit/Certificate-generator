import React, { useState } from "react";
import { apiRequest, PortalUser } from "../api/client";

interface LoginPageProps {
  onLoginSuccess: (user: PortalUser) => void;
}

export const LoginPage: React.FC<LoginPageProps> = ({ onLoginSuccess }) => {
  const [portal, setPortal] = useState<"STUDENT" | "FACULTY" | "ADMIN">("STUDENT");
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [mfaRequired, setMfaRequired] = useState(false);
  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [mode, setMode] = useState<"login" | "forgot" | "reset">("login");
  const [resetToken, setResetToken] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [loading, setLoading] = useState(false);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setInfo("");
    setLoading(true);
    try {
      const res = await apiRequest<{ user?: PortalUser; mfa_required?: boolean }>("/api/auth/login/", {
        method: "POST",
        body: JSON.stringify({ identifier, password, totp_code: totpCode, portal }),
      });
      if (res.mfa_required) {
        setMfaRequired(true);
        setInfo("Enter the 6-digit verification code from your authenticator.");
      } else if (res.user) {
        onLoginSuccess(res.user);
      }
    } catch (err: any) {
      setError(err.message || "Sign in failed.");
    } finally {
      setLoading(false);
    }
  };

  const handleForgot = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setInfo("");
    try {
      const res = await apiRequest<{ detail: string }>("/api/auth/forgot-password/", {
        method: "POST",
        body: JSON.stringify({ identifier }),
      });
      setInfo(res.detail);
    } catch (err: any) {
      setError(err.message);
    }
  };

  const handleResetConfirm = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setInfo("");
    try {
      const res = await apiRequest<{ detail: string }>("/api/auth/reset-password/", {
        method: "POST",
        body: JSON.stringify({ token: resetToken, new_password: newPassword }),
      });
      setInfo(res.detail);
      setMode("login");
    } catch (err: any) {
      setError(err.message);
    }
  };

  return (
    <div className="sis-login-wrapper">
      <header className="sis-topbar">
        <div className="sis-brand">
          <span className="sis-brand-emblem">K</span>
          <span>SIS-KARE</span>
        </div>
        <div className="sis-topbar-main">
          <span>University Certificate Management Portal</span>
        </div>
      </header>

      <div className="sis-login-box">
        <div className="sis-box-header">
          <span>
            {mode === "login"
              ? "Portal Sign In"
              : mode === "forgot"
              ? "Forgot Password"
              : "Reset Password"}
          </span>
        </div>
        <div className="sis-box-body p-3">
          {mode === "login" && (
            <form onSubmit={handleLogin}>
              <div className="mb-3">
                <label className="form-label fw-semibold">Portal Role</label>
                <div className="btn-group w-100" role="group">
                  {(["STUDENT", "FACULTY", "ADMIN"] as const).map((r) => (
                    <button
                      key={r}
                      type="button"
                      className={`btn btn-sm sis-btn ${
                        portal === r ? "sis-btn-primary" : "btn-outline-secondary"
                      }`}
                      onClick={() => {
                        setPortal(r);
                        setMfaRequired(false);
                        setError("");
                      }}
                    >
                      {r === "STUDENT" ? "Student" : r === "FACULTY" ? "Faculty" : "Administrator"}
                    </button>
                  ))}
                </div>
              </div>

              <div className="mb-3">
                <label className="form-label">
                  {portal === "STUDENT" ? "Registration Number" : "Username / Staff ID"}
                </label>
                <input
                  type="text"
                  className="form-control"
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                  required
                  autoFocus
                />
              </div>

              <div className="mb-3">
                <label className="form-label">Password</label>
                <input
                  type="password"
                  className="form-control"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </div>

              {mfaRequired && (
                <div className="mb-3">
                  <label className="form-label">Authenticator Code (MFA)</label>
                  <input
                    type="text"
                    className="form-control"
                    value={totpCode}
                    onChange={(e) => setTotpCode(e.target.value)}
                    placeholder="6-digit code"
                    required
                  />
                </div>
              )}

              {error && <div className="alert alert-danger py-2 rounded-0">{error}</div>}
              {info && <div className="alert alert-info py-2 rounded-0">{info}</div>}

              <div className="d-flex justify-content-between align-items-center mt-3">
                <button
                  type="submit"
                  className="btn sis-btn sis-btn-primary"
                  disabled={loading}
                >
                  {loading ? "Signing In..." : "Login"}
                </button>
                <div className="d-flex gap-2">
                  <button
                    type="button"
                    className="btn btn-link btn-sm p-0"
                    onClick={() => setMode("forgot")}
                  >
                    Forgot Password?
                  </button>
                  <button
                    type="button"
                    className="btn btn-link btn-sm p-0"
                    onClick={() => setMode("reset")}
                  >
                    Have Reset Token?
                  </button>
                </div>
              </div>
            </form>
          )}

          {mode === "forgot" && (
            <form onSubmit={handleForgot}>
              <div className="mb-3">
                <label className="form-label">Registration Number or Username</label>
                <input
                  type="text"
                  className="form-control"
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                  required
                />
              </div>
              {error && <div className="alert alert-danger py-2 rounded-0">{error}</div>}
              {info && <div className="alert alert-info py-2 rounded-0">{info}</div>}
              <div className="d-flex justify-content-between">
                <button type="submit" className="btn sis-btn sis-btn-primary">
                  Request Reset
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-secondary sis-btn"
                  onClick={() => setMode("login")}
                >
                  Back to Login
                </button>
              </div>
            </form>
          )}

          {mode === "reset" && (
            <form onSubmit={handleResetConfirm}>
              <div className="mb-3">
                <label className="form-label">Reset Token</label>
                <input
                  type="text"
                  className="form-control"
                  value={resetToken}
                  onChange={(e) => setResetToken(e.target.value)}
                  required
                />
              </div>
              <div className="mb-3">
                <label className="form-label">New Password</label>
                <input
                  type="password"
                  className="form-control"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  required
                />
              </div>
              {error && <div className="alert alert-danger py-2 rounded-0">{error}</div>}
              {info && <div className="alert alert-info py-2 rounded-0">{info}</div>}
              <div className="d-flex justify-content-between">
                <button type="submit" className="btn sis-btn sis-btn-primary">
                  Reset Password
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-secondary sis-btn"
                  onClick={() => setMode("login")}
                >
                  Back to Login
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
};
