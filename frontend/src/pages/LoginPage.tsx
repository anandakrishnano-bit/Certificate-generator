import React, { useEffect, useState } from "react";
import { apiRequest, getEnvironmentContext, PortalUser, subscribeEnvironmentContext } from "../api/client";
import type { PortalKind } from "../App";
import { CampusVisual } from "../components/CampusVisual";
import { CmsInlineSpinner, CmsTopProgress } from "../components/CmsLoader";

interface LoginPageProps {
  activePortal: PortalKind;
  onLoginSuccess: (user: PortalUser) => void;
}

const PORTAL_META: Record<PortalKind, { badge: string; heading: string; subtitle: string }> = {
  STUDENT: {
    badge: "Student Portal",
    heading: "Student Sign In",
    subtitle: "CMS — Certificate Management System",
  },
  FACULTY: {
    badge: "Faculty Portal",
    heading: "Faculty Sign In",
    subtitle: "CMS — Certificate Management System",
  },
  ADMIN: {
    badge: "Administrator Portal",
    heading: "Administrator Sign In",
    subtitle: "CMS — Certificate Management System",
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

  // Student identity & passcode / first-time email activation state
  const [studentPasscode, setStudentPasscode] = useState("");
  const [showPasscode, setShowPasscode] = useState(false);
  const [verificationEmail, setVerificationEmail] = useState("");
  const [firstTimeMode, setFirstTimeMode] = useState(false);
  const [challengeId, setChallengeId] = useState("");
  const [maskedDest, setMaskedDest] = useState("");
  const [studentOtp, setStudentOtp] = useState("");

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
      const payload: Record<string, unknown> = {
        register_number: identifier,
        full_name: fullName,
        passcode: studentPasscode,
      };
      if (firstTimeMode && verificationEmail.trim()) {
        payload.verification_email = verificationEmail.trim();
      }
      const res = await apiRequest<{
        user?: PortalUser;
        otp_required?: boolean;
        challenge_id?: string;
        masked_destination?: string;
      }>("/api/auth/student/initiate/", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (res.user) {
        onLoginSuccess(res.user);
        return;
      }
      if (res.otp_required && res.challenge_id) {
        setChallengeId(res.challenge_id);
        setMaskedDest(res.masked_destination || "registered institutional email");
        setInfo(
          `Identity verified. Enter the 6-digit verification code sent to ${res.masked_destination || "your institutional email"}.`
        );
      }
    } catch (err: any) {
      if (err?.data?.needs_passcode_setup) {
        setFirstTimeMode(true);
      }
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
        body: JSON.stringify({ challenge_id: challengeId, code: studentOtp, passcode: studentPasscode }),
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
      const loginPayload: Record<string, string> = { identifier, password, portal };
      if (mfaRequired && totpCode.trim()) {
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

  const cardHeading =
    mode === "login"
      ? meta.heading
      : mode === "forgot"
      ? "Password Reset Request"
      : "Reset Password";

  return (
    <div className="cms-split-login">
      <CmsTopProgress active={loading} />
      <CampusVisual portal={portal} />

      <main className="cms-login-panel">
        <div className="cms-auth-card">
          <div className="cms-auth-banner-plate">
            <img
              src="/branding/college-banner.png"
              alt="Kalasalingam Academy of Research and Education"
              className="cms-college-banner"
            />
          </div>

          <div className="cms-auth-body">
            <div className="d-flex flex-wrap align-items-center justify-content-between gap-2">
              <span className="cms-portal-role-badge">{meta.badge}</span>
              {envCtx.isStaging && (
                <span className="cms-staging-pill" title="Temporary testing environment">
                  {envCtx.label}
                </span>
              )}
            </div>

            <h1 className="cms-auth-title">{cardHeading}</h1>
            <p className="cms-auth-subtitle">{meta.subtitle}</p>

            {envCtx.isStaging && (
              <div className="cms-staging-banner mb-3" role="note">
                <strong>{envCtx.label}:</strong> Temporary testing server (synthetic data only).
              </div>
            )}

            {mode === "login" && (
              <>
                {portal === "STUDENT" && !challengeId && (
                  <form onSubmit={handleStudentInitiate} noValidate={false}>
                    <div className="mb-3">
                      <label className="cms-form-label" htmlFor="cms-student-reg">
                        Register Number
                      </label>
                      <input
                        id="cms-student-reg"
                        type="text"
                        className="cms-form-input"
                        value={identifier}
                        onChange={(e) => setIdentifier(e.target.value)}
                        placeholder="Enter your registration number"
                        autoComplete="username"
                        required
                        autoFocus
                      />
                    </div>

                    <div className="mb-3">
                      <label className="cms-form-label" htmlFor="cms-student-name">
                        Full Name
                      </label>
                      <input
                        id="cms-student-name"
                        type="text"
                        className="cms-form-input"
                        value={fullName}
                        onChange={(e) => setFullName(e.target.value)}
                        placeholder="As per official university records"
                        autoComplete="name"
                        required
                      />
                    </div>

                    {firstTimeMode && (
                      <div className="mb-3">
                        <label className="cms-form-label" htmlFor="cms-student-email">
                          Registered Institutional Email
                        </label>
                        <input
                          id="cms-student-email"
                          type="email"
                          className="cms-form-input"
                          value={verificationEmail}
                          onChange={(e) => setVerificationEmail(e.target.value)}
                          placeholder="Email stored in official Master Data"
                          autoComplete="email"
                          required
                        />
                      </div>
                    )}

                    <div className="mb-2">
                      <label className="cms-form-label" htmlFor="cms-student-passcode">
                        {firstTimeMode
                          ? "Create Personal Student Passcode (min 6 characters)"
                          : "Personal Student Passcode"}
                      </label>
                      <div className="cms-input-group">
                        <input
                          id="cms-student-passcode"
                          type={showPasscode ? "text" : "password"}
                          className="cms-form-input cms-form-input-pw"
                          value={studentPasscode}
                          onChange={(e) => setStudentPasscode(e.target.value)}
                          placeholder={
                            firstTimeMode
                              ? "Choose a personal passcode"
                              : "Enter your personal passcode"
                          }
                          autoComplete={firstTimeMode ? "new-password" : "current-password"}
                          minLength={6}
                          required
                        />
                        <button
                          type="button"
                          className="cms-pw-toggle"
                          onClick={() => setShowPasscode((v) => !v)}
                          aria-label={showPasscode ? "Hide passcode" : "Show passcode"}
                        >
                          {showPasscode ? "Hide" : "Show"}
                        </button>
                      </div>
                    </div>

                    <div className="mb-3">
                      <button
                        type="button"
                        className="cms-secondary-link"
                        onClick={() => {
                          setFirstTimeMode((v) => !v);
                          setError("");
                          setInfo("");
                        }}
                      >
                        {firstTimeMode
                          ? "Already activated? Sign in with Passcode"
                          : "First-time student sign-in? Verify Registered Email"}
                      </button>
                    </div>

                    {error && (
                      <div className="alert alert-danger py-2 mb-3 small" role="alert">
                        {error}
                      </div>
                    )}
                    {info && (
                      <div className="alert alert-info py-2 mb-3 small" role="status">
                        {info}
                      </div>
                    )}

                    <button type="submit" className="cms-submit-btn" disabled={loading}>
                      {loading ? (
                        <CmsInlineSpinner label="Verifying..." />
                      ) : firstTimeMode ? (
                        "Verify Email & Activate Account"
                      ) : (
                        "Sign In"
                      )}
                    </button>
                  </form>
                )}

                {portal === "STUDENT" && challengeId && (
                  <form onSubmit={handleStudentVerify}>
                    <div className="mb-3 small text-muted">
                      Verifying <strong>{identifier}</strong> via {maskedDest}
                    </div>
                    <div className="mb-3">
                      <label className="cms-form-label" htmlFor="cms-student-otp">
                        6-Digit Email Verification Code
                      </label>
                      <input
                        id="cms-student-otp"
                        type="text"
                        className="cms-form-input"
                        value={studentOtp}
                        onChange={(e) => setStudentOtp(e.target.value)}
                        placeholder="Enter 6-digit verification code"
                        inputMode="numeric"
                        required
                        autoFocus
                      />
                    </div>
                    {error && (
                      <div className="alert alert-danger py-2 mb-3 small" role="alert">
                        {error}
                      </div>
                    )}
                    {info && (
                      <div className="alert alert-info py-2 mb-3 small" role="status">
                        {info}
                      </div>
                    )}
                    <div className="d-flex flex-wrap gap-2">
                      <button type="submit" className="cms-submit-btn flex-grow-1" disabled={loading}>
                        {loading ? <CmsInlineSpinner label="Signing In..." /> : "Verify & Sign In"}
                      </button>
                      <button
                        type="button"
                        className="btn btn-outline-secondary cms-btn"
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
                      <label className="cms-form-label" htmlFor="cms-staff-id">
                        Username / Staff ID
                      </label>
                      <input
                        id="cms-staff-id"
                        type="text"
                        className="cms-form-input"
                        value={identifier}
                        onChange={(e) => setIdentifier(e.target.value)}
                        placeholder="Enter your staff ID or username"
                        autoComplete="username"
                        required
                        autoFocus
                      />
                    </div>

                    <div className="mb-3">
                      <label className="cms-form-label" htmlFor="cms-staff-password">
                        Password
                      </label>
                      <div className="cms-input-group">
                        <input
                          id="cms-staff-password"
                          type={showPassword ? "text" : "password"}
                          className="cms-form-input cms-form-input-pw"
                          value={password}
                          onChange={(e) => setPassword(e.target.value)}
                          placeholder="Enter your password"
                          autoComplete="current-password"
                          required
                        />
                        <button
                          type="button"
                          className="cms-pw-toggle"
                          onClick={() => setShowPassword((v) => !v)}
                          aria-label={showPassword ? "Hide password" : "Show password"}
                        >
                          {showPassword ? "Hide" : "Show"}
                        </button>
                      </div>
                    </div>

                    {mfaRequired && (
                      <div className="mb-3">
                        <label className="cms-form-label" htmlFor="cms-mfa-code">
                          {useBackupCode
                            ? "Single-Use Backup Recovery Code"
                            : "Authenticator Code (MFA)"}
                        </label>
                        <input
                          id="cms-mfa-code"
                          type="text"
                          className="cms-form-input"
                          value={totpCode}
                          onChange={(e) => setTotpCode(e.target.value)}
                          placeholder={useBackupCode ? "e.g. A1B2-C3D4" : "6-digit code"}
                          autoComplete="one-time-code"
                          required
                        />
                        <button
                          type="button"
                          className="cms-secondary-link mt-1"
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
                      <div className="alert alert-danger py-2 mb-3 small" role="alert">
                        {error}
                      </div>
                    )}
                    {info && (
                      <div className="alert alert-info py-2 mb-3 small" role="status">
                        {info}
                      </div>
                    )}

                    <button type="submit" className="cms-submit-btn mb-3" disabled={loading}>
                      {loading ? <CmsInlineSpinner label="Signing In..." /> : "Sign In"}
                    </button>

                    <div className="d-flex flex-wrap justify-content-between gap-2 pt-1 border-top">
                      <button
                        type="button"
                        className="cms-secondary-link"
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
                        className="cms-secondary-link"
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
                  Enter your registered Staff ID or institutional email address. Your request will be
                  reviewed by the Administrator for verification.
                </p>
                <div className="mb-3">
                  <label className="cms-form-label" htmlFor="cms-forgot-id">
                    Staff ID or Email Address
                  </label>
                  <input
                    id="cms-forgot-id"
                    type="text"
                    className="cms-form-input"
                    value={identifier}
                    onChange={(e) => setIdentifier(e.target.value)}
                    required
                  />
                </div>
                {error && (
                  <div className="alert alert-danger py-2 mb-3 small" role="alert">
                    {error}
                  </div>
                )}
                {info && (
                  <div className="alert alert-info py-2 mb-3 small" role="status">
                    {info}
                  </div>
                )}
                <div className="d-flex flex-wrap gap-2">
                  <button type="submit" className="cms-submit-btn flex-grow-1" disabled={loading}>
                    {loading ? <CmsInlineSpinner label="Submitting..." /> : "Submit Reset Request"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-secondary cms-btn"
                    onClick={() => setMode("login")}
                  >
                    Back to Sign In
                  </button>
                </div>
              </form>
            )}

            {mode === "reset" && (
              <form onSubmit={handleResetConfirm}>
                <div className="mb-3">
                  <label className="cms-form-label" htmlFor="cms-reset-token">
                    Approved Reset Token
                  </label>
                  <input
                    id="cms-reset-token"
                    type="text"
                    className="cms-form-input"
                    value={resetToken}
                    onChange={(e) => setResetToken(e.target.value)}
                    required
                  />
                </div>
                <div className="mb-3">
                  <label className="cms-form-label" htmlFor="cms-reset-newpw">
                    New Password
                  </label>
                  <input
                    id="cms-reset-newpw"
                    type="password"
                    className="cms-form-input"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    required
                  />
                </div>
                {error && (
                  <div className="alert alert-danger py-2 mb-3 small" role="alert">
                    {error}
                  </div>
                )}
                {info && (
                  <div className="alert alert-info py-2 mb-3 small" role="status">
                    {info}
                  </div>
                )}
                <div className="d-flex flex-wrap gap-2">
                  <button type="submit" className="cms-submit-btn flex-grow-1" disabled={loading}>
                    {loading ? <CmsInlineSpinner label="Updating..." /> : "Reset Password"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-outline-secondary cms-btn"
                    onClick={() => setMode("login")}
                  >
                    Back to Sign In
                  </button>
                </div>
              </form>
            )}
          </div>
        </div>
      </main>
    </div>
  );
};
