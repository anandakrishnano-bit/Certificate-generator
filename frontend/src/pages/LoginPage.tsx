import React, { useState } from "react";
import { apiRequest, PortalUser } from "../api/client";
import type { PortalKind } from "../App";
import { UcertInlineSpinner, UcertTopProgress } from "../components/UcertLoader";

interface LoginPageProps {
  activePortal: PortalKind;
  portalLinks?: { student: string; faculty: string; admin: string };
  onLoginSuccess: (user: PortalUser) => void;
}

const PORTAL_TITLES: Record<PortalKind, string> = {
  STUDENT: "U-CERT — University Certificate Management System (Student Portal)",
  FACULTY: "U-CERT — University Certificate Management System (Faculty Portal)",
  ADMIN: "U-CERT — University Certificate Management System (Administrator Portal)",
};

export const LoginPage: React.FC<LoginPageProps> = ({ activePortal, portalLinks, onLoginSuccess }) => {
  const portal = activePortal;
  const [identifier, setIdentifier] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [totpCode, setTotpCode] = useState("");
  const [mfaRequired, setMfaRequired] = useState(false);

  // Student password-free challenge state
  const [challengeId, setChallengeId] = useState("");
  const [maskedDest, setMaskedDest] = useState("");
  const [studentOtp, setStudentOtp] = useState("");
  const [devCodeHint, setDevCodeHint] = useState("");

  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [mode, setMode] = useState<"login" | "forgot" | "reset">("login");
  const [resetToken, setResetToken] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [loading, setLoading] = useState(false);

  const handleStudentInitiate = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setInfo("");
    setLoading(true);
    try {
      const res = await apiRequest<{
        user?: PortalUser;
        challenge_id?: string;
        masked_destination?: string;
        dev_verification_code?: string;
      }>("/api/auth/student/initiate/", {
        method: "POST",
        body: JSON.stringify({ register_number: identifier, full_name: fullName }),
      });
      if (res.user) {
        onLoginSuccess(res.user);
        return;
      }
      setChallengeId(res.challenge_id || "");
      setMaskedDest(res.masked_destination || "registered institutional contact");
      setDevCodeHint(res.dev_verification_code || "");
      setInfo(
        `Identity matched. Enter the 6-digit verification code sent to ${res.masked_destination || "your institutional contact"} (or an administrator-issued activation code).`
      );
    } catch (err: any) {
      setError(err.message || "Student verification failed.");
    } finally {
      setLoading(false);
    }
  };

  const handleStudentVerify = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setInfo("");
    setLoading(true);
    try {
      const res = await apiRequest<{ user: PortalUser }>("/api/auth/student/verify/", {
        method: "POST",
        body: JSON.stringify({ challenge_id: challengeId, code: studentOtp }),
      });
      if (res.user) {
        onLoginSuccess(res.user);
      }
    } catch (err: any) {
      setError(err.message || "Invalid verification code.");
    } finally {
      setLoading(false);
    }
  };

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
    setLoading(true);
    try {
      const res = await apiRequest<{ detail: string }>("/api/auth/forgot-password/", {
        method: "POST",
        body: JSON.stringify({ identifier }),
      });
      setInfo(res.detail);
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const handleResetConfirm = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setInfo("");
    setLoading(true);
    try {
      const res = await apiRequest<{ detail: string }>("/api/auth/reset-password/", {
        method: "POST",
        body: JSON.stringify({ token: resetToken, new_password: newPassword }),
      });
      setInfo(res.detail);
      setMode("login");
      setResetToken("");
      setNewPassword("");
    } catch (err: any) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="ucert-login-wrapper">
      <UcertTopProgress active={loading} />
      <header className="ucert-topbar">
        <div className="ucert-brand">
          <span className="ucert-brand-emblem">UC</span>
          <span>U-CERT</span>
        </div>
        <div className="ucert-topbar-main">
          <span>{PORTAL_TITLES[portal]}</span>
        </div>
      </header>

      <div className="ucert-login-box">
        <div className="ucert-box-header">
          <span>
            {mode === "login"
              ? `${portal === "STUDENT" ? "Student" : portal === "FACULTY" ? "Faculty" : "Administrator"} Sign In`
              : mode === "forgot"
              ? "Forgot Password (Admin Review)"
              : "Reset Password"}
          </span>
        </div>
        <div className="ucert-box-body p-3">
          {mode === "login" && (
            <>

              {portal === "STUDENT" && !challengeId && (
                <form onSubmit={handleStudentInitiate}>
                  <div className="mb-3">
                    <label className="form-label">Register Number</label>
                    <input
                      type="text"
                      className="form-control"
                      value={identifier}
                      onChange={(e) => setIdentifier(e.target.value)}
                      placeholder="Enter your registration number"
                      required
                      autoFocus
                    />
                  </div>
                  <div className="mb-3">
                    <label className="form-label">Full Name</label>
                    <input
                      type="text"
                      className="form-control"
                      value={fullName}
                      onChange={(e) => setFullName(e.target.value)}
                      placeholder="As per official university records"
                      required
                    />
                  </div>
                  {error && <div className="alert alert-danger py-2 rounded-0">{error}</div>}
                  {info && <div className="alert alert-info py-2 rounded-0">{info}</div>}
                  <button
                    type="submit"
                    className="btn ucert-btn ucert-btn-primary w-100"
                    disabled={loading}
                  >
                    {loading ? <UcertInlineSpinner label="Signing In..." /> : "Sign In"}
                  </button>
                </form>
              )}

              {portal === "STUDENT" && challengeId && (
                <form onSubmit={handleStudentVerify}>
                  <div className="mb-2 small text-muted">
                    Verifying <strong>{identifier}</strong> via {maskedDest}
                  </div>
                  {devCodeHint && (
                    <div className="alert alert-secondary py-1 px-2 small rounded-0">
                      Local Dev Verification Code: <strong>{devCodeHint}</strong>
                    </div>
                  )}
                  <div className="mb-3">
                    <label className="form-label">6-Digit Verification / Activation Code</label>
                    <input
                      type="text"
                      className="form-control"
                      value={studentOtp}
                      onChange={(e) => setStudentOtp(e.target.value)}
                      placeholder="Enter 6-digit code"
                      required
                      autoFocus
                    />
                  </div>
                  {error && <div className="alert alert-danger py-2 rounded-0">{error}</div>}
                  {info && <div className="alert alert-info py-2 rounded-0">{info}</div>}
                  <div className="d-flex gap-2">
                    <button
                      type="submit"
                      className="btn ucert-btn ucert-btn-primary flex-grow-1"
                      disabled={loading}
                    >
                      {loading ? <UcertInlineSpinner label="Signing In..." /> : "Verify & Sign In"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary ucert-btn"
                      onClick={() => {
                        setChallengeId("");
                        setStudentOtp("");
                        setError("");
                      }}
                    >
                      Back
                    </button>
                  </div>
                </form>
              )}

              {portal !== "STUDENT" && (
                <form onSubmit={handleLogin}>
                  <div className="mb-3">
                    <label className="form-label">Username / Staff ID</label>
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
                      className="btn ucert-btn ucert-btn-primary"
                      disabled={loading}
                    >
                      {loading ? <UcertInlineSpinner label="Signing In..." /> : "Login"}
                    </button>
                    <div className="d-flex gap-2">
                      <button
                        type="button"
                        className="btn btn-link btn-sm p-0"
                        onClick={() => {
                          setMode("forgot");
                          setError("");
                          setInfo("");
                        }}
                      >
                        Forgot Password?
                      </button>
                      <button
                        type="button"
                        className="btn btn-link btn-sm p-0"
                        onClick={() => {
                          setMode("reset");
                          setError("");
                          setInfo("");
                        }}
                      >
                        Have Reset Token?
                      </button>
                    </div>
                  </div>
                </form>
              )}
            </>
          )}

          {mode === "forgot" && (
            <form onSubmit={handleForgot}>
              <p className="small text-muted">
                Enter your registered Faculty ID or institutional email address. Your request will be
                sent to the Administrator for identity verification.
              </p>
              <div className="mb-3">
                <label className="form-label">Faculty ID or Email Address</label>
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
                <button type="submit" className="btn ucert-btn ucert-btn-primary" disabled={loading}>
                  {loading ? <UcertInlineSpinner label="Submitting..." /> : "Submit Reset Request"}
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-secondary ucert-btn"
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
                <label className="form-label">Approved Reset Token</label>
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
                <button type="submit" className="btn ucert-btn ucert-btn-primary" disabled={loading}>
                  {loading ? <UcertInlineSpinner label="Updating..." /> : "Reset Password"}
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-secondary ucert-btn"
                  onClick={() => setMode("login")}
                >
                  Back to Login
                </button>
              </div>
            </form>
          )}
        </div>
        <div className="px-3 py-2 border-top bg-light d-flex justify-content-between small text-muted">
          <span>Portals:</span>
          <div className="d-flex gap-3">
            {(() => {
              const h = window.location.hostname.toLowerCase();
              const usePathRouting =
                h === "localhost" ||
                h === "127.0.0.1" ||
                h.endsWith(".local") ||
                h.endsWith(".trycloudflare.com") ||
                !portalLinks?.student ||
                portalLinks.student.includes("ucert.local") ||
                portalLinks.student.includes("ucert.example.edu");
              return (
                <>
                  <a href={usePathRouting ? "/student" : portalLinks.student}>Student</a>
                  <a href={usePathRouting ? "/faculty" : portalLinks.faculty}>Faculty</a>
                  <a href={usePathRouting ? "/admin" : portalLinks.admin}>Administrator</a>
                </>
              );
            })()}
          </div>
        </div>
      </div>
    </div>
  );
};
