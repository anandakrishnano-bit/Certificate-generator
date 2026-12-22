import React, { useEffect, useState } from "react";
import { apiRequest, getEnvironmentContext, PortalUser, subscribeEnvironmentContext } from "../api/client";
import type { PortalKind } from "../App";
import { CmsInlineSpinner, CmsTopProgress } from "../components/CmsLoader";
import { getCrossPortalLinks } from "../utils/portalLinks";

interface LoginPageProps {
  activePortal: PortalKind;
  onLoginSuccess: (user: PortalUser) => void;
}

const PORTAL_META: Record<
  PortalKind,
  {
    portalName: string;
    signInHeading: string;
    topbarLabel: string;
  }
> = {
  STUDENT: {
    portalName: "Student Portal",
    signInHeading: "Student Sign In",
    topbarLabel: "Certificate Management System — Student Portal",
  },
  FACULTY: {
    portalName: "Faculty Portal",
    signInHeading: "Faculty Sign In",
    topbarLabel: "Certificate Management System — Faculty Portal",
  },
  ADMIN: {
    portalName: "Administrator Portal",
    signInHeading: "Administrator Sign In",
    topbarLabel: "Certificate Management System — Administrator Portal",
  },
};

export const LoginPage: React.FC<LoginPageProps> = ({ activePortal, onLoginSuccess }) => {
  const portal = activePortal;
  const meta = PORTAL_META[portal];
  const [envCtx, setEnvCtx] = useState(() => getEnvironmentContext());
  useEffect(() => subscribeEnvironmentContext(setEnvCtx), []);

  const [identifier, setIdentifier] = useState("");
  const [fullName, setFullName] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [totpCode, setTotpCode] = useState("");
  const [mfaRequired, setMfaRequired] = useState(false);
  const [useBackupCode, setUseBackupCode] = useState(false);

  const [error, setError] = useState("");
  const [info, setInfo] = useState("");
  const [mode, setMode] = useState<"login" | "forgot" | "reset">("login");
  const [resetToken, setResetToken] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [loading, setLoading] = useState(false);

  const handleStudentLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setInfo("");
    setLoading(true);
    try {
      const res = await apiRequest<{ user?: PortalUser }>("/api/auth/student/initiate/", {
        method: "POST",
        body: JSON.stringify({
          register_number: identifier,
          full_name: fullName,
        }),
      });
      if (res.user) {
        onLoginSuccess(res.user);
      }
    } catch (err: any) {
      setError(err.message || "Student sign in failed.");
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
      const loginPayload: Record<string, string> = { identifier: identifier.trim(), password, portal };
      if (portal === "ADMIN" && mfaRequired && totpCode.trim()) {
        if (useBackupCode || totpCode.trim().includes("-")) {
          loginPayload.backup_code = totpCode.trim();
        } else {
          loginPayload.totp_code = totpCode.trim();
        }
      }
      const res = await apiRequest<{ user?: PortalUser; mfa_required?: boolean }>("/api/auth/login/", {
        method: "POST",
        body: JSON.stringify(loginPayload),
      });
      if (portal === "ADMIN" && res.mfa_required) {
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

  const crossPortalLinks = getCrossPortalLinks(portal, "login");

  const formHeading =
    mode === "login"
      ? meta.signInHeading
      : mode === "forgot"
      ? "Forgot Password Request"
      : "Reset Password";

  return (
    <div className="cms-login-page">
      <CmsTopProgress active={loading} />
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
          <span className="cms-topbar-title">{meta.topbarLabel}</span>
          {envCtx.isStaging && (
            <span className="cms-staging-pill ms-auto" title="Non-production testing environment">
              {envCtx.label}
            </span>
          )}
        </div>
      </header>

      <main className="cms-login-workspace">
        <div className="cms-erp-window">
          <div className="cms-erp-window-bar">
            <span>CMS — Certificate Management System</span>
            <span className="cms-erp-window-role">{meta.portalName}</span>
          </div>

          <div className="cms-erp-banner-bar">
            <img
              src="/branding/college-banner.png"
              alt="Institution Crest and Official Header Banner"
              className="cms-college-banner"
            />
          </div>

          <section className="cms-erp-form-pane" aria-label={formHeading}>
            {envCtx.isStaging && (
              <div className="cms-staging-banner mb-3" role="note">
                <strong>{envCtx.label}:</strong> Testing server using synthetic records only.
              </div>
            )}

            <h1 className="cms-erp-form-title">{formHeading}</h1>
            <p className="cms-erp-form-subtitle">
              Enter your credentials to continue to {meta.portalName}.
            </p>

            {mode === "login" && (
              <>
                {portal === "STUDENT" && (
                  <form onSubmit={handleStudentLogin}>
                    <div className="mb-3">
                      <label className="form-label fw-semibold" htmlFor="cms-student-reg">
                        Register Number
                      </label>
                      <input
                        id="cms-student-reg"
                        type="text"
                        className="form-control"
                        value={identifier}
                        onChange={(e) => setIdentifier(e.target.value)}
                        placeholder="Enter registration number"
                        autoComplete="username"
                        required
                        autoFocus
                      />
                    </div>

                    <div className="mb-3">
                      <label className="form-label fw-semibold" htmlFor="cms-student-name">
                        Full Name
                      </label>
                      <input
                        id="cms-student-name"
                        type="text"
                        className="form-control"
                        value={fullName}
                        onChange={(e) => setFullName(e.target.value)}
                        placeholder="As per official university records"
                        autoComplete="name"
                        required
                      />
                    </div>

                    {error && (
                      <div className="alert alert-danger py-2 rounded-0 mb-3" role="alert">
                        {error}
                      </div>
                    )}
                    {info && (
                      <div className="alert alert-info py-2 rounded-0 mb-3" role="status">
                        {info}
                      </div>
                    )}

                    <button
                      type="submit"
                      className="btn cms-btn cms-btn-primary w-100 py-2 fw-semibold"
                      disabled={loading}
                    >
                      {loading ? <CmsInlineSpinner label="Signing In..." /> : "Sign In"}
                    </button>
                  </form>
                )}

                {portal !== "STUDENT" && (
                  <form onSubmit={handleLogin}>
                    <div className="mb-3">
                      <label className="form-label fw-semibold" htmlFor="cms-staff-id">
                        Username / Staff ID
                      </label>
                      <input
                        id="cms-staff-id"
                        type="text"
                        className="form-control"
                        value={identifier}
                        onChange={(e) => setIdentifier(e.target.value)}
                        placeholder="Enter staff ID or username"
                        autoComplete="username"
                        required
                        autoFocus
                      />
                    </div>

                    <div className="mb-3">
                      <label className="form-label fw-semibold" htmlFor="cms-staff-password">
                        Password
                      </label>
                      <div className="input-group">
                        <input
                          id="cms-staff-password"
                          type={showPassword ? "text" : "password"}
                          className="form-control"
                          value={password}
                          onChange={(e) => setPassword(e.target.value)}
                          placeholder="Enter password"
                          autoComplete="current-password"
                          required
                        />
                        <button
                          type="button"
                          className="btn cms-pw-toggle-btn"
                          onClick={() => setShowPassword((v) => !v)}
                          aria-label={showPassword ? "Hide password" : "Show password"}
                        >
                          {showPassword ? "Hide" : "Show"}
                        </button>
                      </div>
                    </div>

                    {portal === "ADMIN" && mfaRequired && (
                      <div className="mb-3">
                        <label className="form-label fw-semibold" htmlFor="cms-mfa-code">
                          {useBackupCode
                            ? "Single-Use Backup Recovery Code"
                            : "Authenticator Code (MFA)"}
                        </label>
                        <input
                          id="cms-mfa-code"
                          type="text"
                          className="form-control"
                          value={totpCode}
                          onChange={(e) => setTotpCode(e.target.value)}
                          placeholder={useBackupCode ? "e.g. A1B2-C3D4" : "6-digit code"}
                          autoComplete="one-time-code"
                          required
                        />
                        <button
                          type="button"
                          className="cms-erp-link-btn mt-1"
                          onClick={() => {
                            setUseBackupCode((v) => !v);
                            setTotpCode("");
                          }}
                        >
                          {useBackupCode
                            ? "Use 6-digit authenticator code instead"
                            : "Lost authenticator? Use a single-use backup code"}
                        </button>
                      </div>
                    )}

                    {error && (
                      <div className="alert alert-danger py-2 rounded-0 mb-3" role="alert">
                        {error}
                      </div>
                    )}
                    {info && (
                      <div className="alert alert-info py-2 rounded-0 mb-3" role="status">
                        {info}
                      </div>
                    )}

                    <button
                      type="submit"
                      className="btn cms-btn cms-btn-primary w-100 py-2 fw-semibold mb-3"
                      disabled={loading}
                    >
                      {loading ? <CmsInlineSpinner label="Signing In..." /> : "Sign In"}
                    </button>

                    <div className="d-flex flex-wrap justify-content-between gap-2 pt-2 border-top">
                      <button
                        type="button"
                        className="cms-erp-link-btn"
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
                        className="cms-erp-link-btn"
                        onClick={() => {
                          setMode("reset");
                          setError("");
                          setInfo("");
                        }}
                      >
                        Have Reset Token?
                      </button>
                    </div>
                  </form>
                )}
              </>
            )}

            {mode === "forgot" && (
              <form onSubmit={handleForgot}>
                <p className="small text-muted mb-3">
                  Enter your registered Staff ID or institutional email address. Your request will
                  be submitted to the Administrator for identity verification.
                </p>
                <div className="mb-3">
                  <label className="form-label fw-semibold" htmlFor="cms-forgot-id">
                    Staff ID or Email Address
                  </label>
                  <input
                    id="cms-forgot-id"
                    type="text"
                    className="form-control"
                    value={identifier}
                    onChange={(e) => setIdentifier(e.target.value)}
                    required
                  />
                </div>
                {error && (
                  <div className="alert alert-danger py-2 rounded-0 mb-3" role="alert">
                    {error}
                  </div>
                )}
                {info && (
                  <div className="alert alert-info py-2 rounded-0 mb-3" role="status">
                    {info}
                  </div>
                )}
                <div className="d-flex flex-wrap gap-2">
                  <button
                    type="submit"
                    className="btn cms-btn cms-btn-primary flex-grow-1"
                    disabled={loading}
                  >
                    {loading ? <CmsInlineSpinner label="Submitting..." /> : "Submit Reset Request"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-secondary cms-btn"
                    onClick={() => {
                      setError("");
                      setInfo("");
                      setMode("login");
                    }}
                  >
                    Back to Sign In
                  </button>
                </div>
              </form>
            )}

            {mode === "reset" && (
              <form onSubmit={handleResetConfirm}>
                <div className="mb-3">
                  <label className="form-label fw-semibold" htmlFor="cms-reset-token">
                    Approved Reset Token
                  </label>
                  <input
                    id="cms-reset-token"
                    type="text"
                    className="form-control"
                    value={resetToken}
                    onChange={(e) => setResetToken(e.target.value)}
                    required
                  />
                </div>
                <div className="mb-3">
                  <label className="form-label fw-semibold" htmlFor="cms-reset-newpw">
                    New Password
                  </label>
                  <input
                    id="cms-reset-newpw"
                    type="password"
                    className="form-control"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    required
                  />
                </div>
                {error && (
                  <div className="alert alert-danger py-2 rounded-0 mb-3" role="alert">
                    {error}
                  </div>
                )}
                {info && (
                  <div className="alert alert-info py-2 rounded-0 mb-3" role="status">
                    {info}
                  </div>
                )}
                <div className="d-flex flex-wrap gap-2">
                  <button
                    type="submit"
                    className="btn cms-btn cms-btn-primary flex-grow-1"
                    disabled={loading}
                  >
                    {loading ? <CmsInlineSpinner label="Updating..." /> : "Reset Password"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-secondary cms-btn"
                    onClick={() => {
                      setError("");
                      setInfo("");
                      setMode("login");
                    }}
                  >
                    Back to Sign In
                  </button>
                </div>
              </form>
            )}

            {crossPortalLinks.length > 0 && (
              <nav className="cms-erp-portal-nav" aria-label="Other Portals">
                <span className="cms-erp-portal-nav-label">Other Portals:</span>
                <div className="cms-erp-portal-nav-links">
                  {crossPortalLinks.map((link) => (
                    <a
                      key={link.portal}
                      href={link.href}
                      className="cms-erp-link-btn cms-erp-portal-link"
                    >
                      {link.label}
                    </a>
                  ))}
                </div>
              </nav>
            )}

            {envCtx.privacyNotice &&
              (envCtx.privacyNotice.text ||
                envCtx.privacyNotice.url ||
                envCtx.privacyNotice.officer_contact ||
                envCtx.privacyNotice.minor_note) && (
                <div className="mt-3 pt-2 border-top small text-muted" role="region" aria-label="Privacy Notice">
                  {envCtx.privacyNotice.text && <div>{envCtx.privacyNotice.text}</div>}
                  {envCtx.privacyNotice.minor_note && <div className="mt-1">{envCtx.privacyNotice.minor_note}</div>}
                  {(envCtx.privacyNotice.officer_name || envCtx.privacyNotice.officer_contact) && (
                    <div className="mt-1">
                      Privacy Contact:{" "}
                      {[envCtx.privacyNotice.officer_name, envCtx.privacyNotice.officer_contact].filter(Boolean).join(" — ")}
                    </div>
                  )}
                  {envCtx.privacyNotice.url && /^https?:\/\/|^\/[^/]/i.test(envCtx.privacyNotice.url) && (
                    <div className="mt-1">
                      <a
                        href={envCtx.privacyNotice.url}
                        target={envCtx.privacyNotice.url.startsWith("/") ? undefined : "_blank"}
                        rel={envCtx.privacyNotice.url.startsWith("/") ? undefined : "noopener noreferrer"}
                        className="cms-erp-link-btn"
                      >
                        Privacy Policy Notice
                      </a>
                    </div>
                  )}
                </div>
              )}
          </section>
        </div>
      </main>
    </div>
  );
};
