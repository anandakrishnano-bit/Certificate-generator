import React, { Suspense, useCallback, useEffect, useState } from "react";
import {
  apiRequest,
  confirmServerReachable,
  PortalUser,
  ServerOfflineDetail,
  setEnvironmentContext,
} from "./api/client";
import { ServerOfflineScreen } from "./components/ServerOfflineScreen";
import { CmsInlineSpinner, CmsSkeletonTable, CmsTopProgress } from "./components/CmsLoader";
import { ReauthModalHost } from "./components/ReauthModal";
import { LoginPage } from "./pages/LoginPage";

// Code-split each portal so student/faculty browsers never download admin bundles
const StudentPortal = React.lazy(() =>
  import("./pages/StudentPortal").then((m) => ({ default: m.StudentPortal }))
);
const FacultyPortal = React.lazy(() =>
  import("./pages/FacultyPortal").then((m) => ({ default: m.FacultyPortal }))
);
const AdminPortal = React.lazy(() =>
  import("./pages/AdminPortal").then((m) => ({ default: m.AdminPortal }))
);

export type PortalKind = "STUDENT" | "FACULTY" | "ADMIN";

function detectPortalFromLocation(): PortalKind {
  const host = window.location.hostname.toLowerCase();
  if (host.startsWith("admin.")) return "ADMIN";
  if (host.startsWith("faculty.")) return "FACULTY";
  if (host.startsWith("student.")) return "STUDENT";

  const path = window.location.pathname.toLowerCase();
  if (path.startsWith("/admin")) return "ADMIN";
  if (path.startsWith("/faculty")) return "FACULTY";
  if (path.startsWith("/student")) return "STUDENT";

  const param = new URLSearchParams(window.location.search).get("portal")?.toUpperCase();
  if (param === "ADMIN" || param === "FACULTY" || param === "STUDENT") return param;

  return "STUDENT";
}

export const App: React.FC = () => {
  const [user, setUser] = useState<PortalUser | null>(null);
  const [checking, setChecking] = useState(true);
  const [activePortal, setActivePortal] = useState<PortalKind>(() => detectPortalFromLocation());
  const [serverOffline, setServerOffline] = useState<ServerOfflineDetail | null>(null);

  // Forced password-change gate state (user.must_change_password === true)
  const [curPw, setCurPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [confirmPw, setConfirmPw] = useState("");
  const [gateBusy, setGateBusy] = useState(false);
  const [gateErr, setGateErr] = useState("");
  const [gateInfo, setGateInfo] = useState("");

  // Mandatory Administrator TOTP MFA onboarding gate state
  const [onboardMfaInfo, setOnboardMfaInfo] = useState<{ secret: string; provisioning_uri: string } | null>(null);
  const [onboardTotp, setOnboardTotp] = useState("");
  const [onboardBackupCodes, setOnboardBackupCodes] = useState<string[]>([]);
  const [pendingAdminUser, setPendingAdminUser] = useState<PortalUser | null>(null);

  useEffect(() => {
    const label = activePortal === "STUDENT" ? "Student Portal" : activePortal === "FACULTY" ? "Faculty Portal" : "Administrator Portal";
    document.title = `CMS | ${label}`;
  }, [activePortal]);

  const bootstrapPortal = useCallback(async () => {
    try {
      const ctx = await apiRequest<{
        portal: PortalKind | null;
        authenticated?: boolean;
        environment_label?: string;
        is_staging?: boolean;
        privacy_notice?: any;
        portals: { student: string; faculty: string; admin: string };
      }>("/api/portal/context/").catch(() => null);
      if (ctx?.portal) setActivePortal(ctx.portal);
      if (ctx?.environment_label || ctx?.privacy_notice !== undefined) {
        setEnvironmentContext({
          label: ctx?.environment_label || "PRODUCTION",
          isStaging: Boolean(ctx?.is_staging),
          privacyNotice: ctx?.privacy_notice || null,
        });
      }
      const me =
        ctx === null || ctx.authenticated
          ? await apiRequest<{ user: PortalUser; mfa_session_verified?: boolean }>("/api/auth/me/").catch(() => null)
          : null;
      if (
        me?.user &&
        me.user.role === "ADMIN" &&
        me.user.mfa_enabled &&
        me.mfa_session_verified === false
      ) {
        apiRequest("/api/auth/logout/", { method: "POST" }).catch(() => {});
        setUser(null);
      } else {
        setUser(me?.user ?? null);
      }
    } finally {
      setChecking(false);
    }
  }, []);

  useEffect(() => {
    bootstrapPortal().catch(() => {});

    const clearLegacyDraftStorage = () => {
      try {
        for (let i = sessionStorage.length - 1; i >= 0; i--) {
          const k = sessionStorage.key(i);
          if (k && (k.startsWith("cms_draft_") || k.startsWith("unicert_draft_"))) {
            sessionStorage.removeItem(k);
          }
        }
      } catch {
        // ignore
      }
    };
    const onExpired = () => {
      clearLegacyDraftStorage();
      setUser(null);
    };
    const onOffline = (evt: Event) => {
      const detail = (evt as CustomEvent<ServerOfflineDetail>).detail;
      setServerOffline(
        detail || {
          message: "Unable to communicate with CMS server.",
          status: 0,
          checkedAt: new Date().toLocaleTimeString(),
        }
      );
    };
    const onOnline = () => {
      setServerOffline((prev) => (prev ? null : prev));
    };
    const onBrowserOffline = () => {
      confirmServerReachable()
        .then((reachable) => {
          if (!reachable && !navigator.onLine) {
            setServerOffline({
              message: "Browser network connection appears to be offline.",
              status: 0,
              checkedAt: new Date().toLocaleTimeString(),
            });
          }
        })
        .catch(() => {});
    };
    window.addEventListener("cms:session-expired", onExpired);
    window.addEventListener("cms:server-offline", onOffline);
    window.addEventListener("cms:server-online", onOnline);
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onBrowserOffline);
    return () => {
      window.removeEventListener("cms:session-expired", onExpired);
      window.removeEventListener("cms:server-offline", onOffline);
      window.removeEventListener("cms:server-online", onOnline);
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onBrowserOffline);
    };
  }, [bootstrapPortal]);

  const handleLogout = async () => {
    try {
      await apiRequest("/api/auth/logout/", { method: "POST" });
    } catch {
      // ignore
    }
    try {
      for (let i = sessionStorage.length - 1; i >= 0; i--) {
        const k = sessionStorage.key(i);
        if (k && (k.startsWith("cms_draft_") || k.startsWith("unicert_draft_"))) {
          sessionStorage.removeItem(k);
        }
      }
    } catch {
      // ignore
    }
    setUser(null);
    setOnboardMfaInfo(null);
    setOnboardTotp("");
    setOnboardBackupCodes([]);
    setPendingAdminUser(null);
    setCurPw("");
    setNewPw("");
    setConfirmPw("");
    setGateErr("");
    setGateInfo("");
  };

  const renderPortalView = () => {
    if (checking) {
    return (
      <div className="cms-gate-wrapper">
        <CmsTopProgress active={true} />
        <div className="cms-gate-box p-3">
          <div className="mb-2 fw-semibold">Loading CMS...</div>
          <CmsSkeletonTable rows={3} cols={2} />
        </div>
      </div>
    );
  }

  if (!user) {
    return (
      <LoginPage
        activePortal={activePortal}
        onLoginSuccess={setUser}
      />
    );
  }

  // Strict client-side guard matching backend host/role isolation
  if (user.role !== activePortal) {
    return (
      <div className="cms-gate-wrapper">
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
            <span>CMS — Certificate Management System</span>
          </div>
        </header>
        <div className="cms-gate-box p-3">
          <div className="alert alert-danger rounded-0 mb-3">
            <strong>Access Denied:</strong> Your account ({user.role}) is not authorized for the{" "}
            {activePortal} Portal.
          </div>
          <button type="button" className="btn cms-btn cms-btn-primary w-100" onClick={handleLogout}>
            Sign Out & Return to Portal Login
          </button>
        </div>
      </div>
    );
  }

  // Enforce mandatory password change before any protected portal screen is rendered
  if (user.must_change_password) {
    const handleForcePasswordSubmit = async (e: React.FormEvent) => {
      e.preventDefault();
      setGateErr("");
      setGateInfo("");
      if (newPw !== confirmPw) {
        setGateErr("New password and confirmation password do not match.");
        return;
      }
      setGateBusy(true);
      try {
        const res = await apiRequest<{ detail: string; user: PortalUser }>("/api/auth/change-password/", {
          method: "POST",
          body: JSON.stringify({ current_password: curPw, new_password: newPw }),
        });
        setCurPw("");
        setNewPw("");
        setConfirmPw("");
        setGateInfo(res.detail || "Password updated.");
        if (res.user) setUser(res.user);
      } catch (err: any) {
        setGateErr(err?.message || "Unable to update password.");
      } finally {
        setGateBusy(false);
      }
    };

    return (
      <div className="cms-gate-wrapper">
        <CmsTopProgress active={gateBusy} />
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
            <span>CMS — Mandatory Password Rotation</span>
            <button type="button" className="btn btn-sm btn-outline-light cms-btn" onClick={handleLogout}>
              Sign Out
            </button>
          </div>
        </header>
        <div className="cms-gate-box">
          <div className="cms-box-header">
            <span>Password Change Required Before Portal Access</span>
          </div>
          <div className="cms-box-body p-3">
            <div className="alert alert-warning rounded-0 py-2 small">
              Your account ({user.username}) requires an immediate password update before you can access the{" "}
              {activePortal} Portal.
            </div>
            <form onSubmit={handleForcePasswordSubmit}>
              <div className="mb-2">
                <label className="form-label">Current Password</label>
                <input
                  type="password"
                  className="form-control"
                  value={curPw}
                  onChange={(e) => setCurPw(e.target.value)}
                  required
                  autoFocus
                />
              </div>
              <div className="mb-2">
                <label className="form-label">New Password (min 8 characters)</label>
                <input
                  type="password"
                  className="form-control"
                  value={newPw}
                  onChange={(e) => setNewPw(e.target.value)}
                  minLength={8}
                  required
                />
              </div>
              <div className="mb-3">
                <label className="form-label">Confirm New Password</label>
                <input
                  type="password"
                  className="form-control"
                  value={confirmPw}
                  onChange={(e) => setConfirmPw(e.target.value)}
                  minLength={8}
                  required
                />
              </div>
              {gateErr && <div className="alert alert-danger py-2 rounded-0">{gateErr}</div>}
              {gateInfo && <div className="alert alert-success py-2 rounded-0">{gateInfo}</div>}
              <button type="submit" className="btn cms-btn cms-btn-primary w-100" disabled={gateBusy}>
                {gateBusy ? <CmsInlineSpinner label="Updating Password..." /> : "Update Password & Continue"}
              </button>
            </form>
          </div>
        </div>
      </div>
    );
  }

  // Enforce mandatory TOTP MFA enrollment for all Administrator accounts before AdminPortal access
  if ((user.role === "ADMIN" && !user.mfa_enabled) || (onboardBackupCodes.length > 0 && pendingAdminUser)) {
    const startAdminMfaSetup = async () => {
      setGateErr("");
      setGateBusy(true);
      try {
        const res = await apiRequest<{ secret: string; provisioning_uri: string }>("/api/auth/mfa/setup/", {
          method: "POST",
          body: JSON.stringify({}),
        });
        setOnboardMfaInfo(res);
      } catch (err: any) {
        setGateErr(err?.message || "Failed to initialize MFA setup.");
      } finally {
        setGateBusy(false);
      }
    };

    const completeAdminMfaSetup = async (e: React.FormEvent) => {
      e.preventDefault();
      setGateErr("");
      setGateBusy(true);
      try {
        const res = await apiRequest<{ user: PortalUser; backup_codes?: string[] }>("/api/auth/mfa/enable/", {
          method: "POST",
          body: JSON.stringify({ code: onboardTotp }),
        });
        setOnboardMfaInfo(null);
        setOnboardTotp("");
        if (res.backup_codes && res.backup_codes.length > 0 && res.user) {
          setOnboardBackupCodes(res.backup_codes);
          setPendingAdminUser(res.user);
        } else if (res.user) {
          setUser(res.user);
        }
      } catch (err: any) {
        setGateErr(err?.message || "Invalid verification code.");
      } finally {
        setGateBusy(false);
      }
    };

    return (
      <div className="cms-gate-wrapper">
        <CmsTopProgress active={gateBusy} />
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
            <span>CMS — Mandatory Administrator TOTP MFA Enrollment</span>
            <button type="button" className="btn btn-sm btn-outline-light cms-btn" onClick={handleLogout}>
              Sign Out
            </button>
          </div>
        </header>
        <div className="cms-gate-box">
          <div className="cms-box-header">
            <span>
              {onboardBackupCodes.length > 0
                ? "Save Your Administrator Backup Recovery Codes"
                : "Administrator Multi-Factor Authentication Required"}
            </span>
          </div>
          <div className="cms-box-body p-3">
            {onboardBackupCodes.length > 0 && pendingAdminUser ? (
              <div>
                <div className="alert alert-warning rounded-0 py-2 small">
                  TOTP MFA is now enabled on your Administrator account. Save these 8 single-use recovery codes now — they
                  are displayed <strong>only once</strong> and cannot be retrieved in plaintext later.
                </div>
                <div className="p-2 border bg-light mb-3">
                  <code className="user-select-all">{onboardBackupCodes.join("  |  ")}</code>
                </div>
                <div className="d-flex flex-wrap gap-2">
                  <button
                    type="button"
                    className="btn cms-btn btn-outline-dark"
                    onClick={() => navigator.clipboard?.writeText(onboardBackupCodes.join("\n"))}
                  >
                    Copy Recovery Codes
                  </button>
                  <button
                    type="button"
                    className="btn cms-btn cms-btn-success flex-grow-1"
                    onClick={() => {
                      const nextUser = pendingAdminUser;
                      setOnboardBackupCodes([]);
                      setPendingAdminUser(null);
                      setUser(nextUser);
                    }}
                  >
                    I Have Saved My Recovery Codes — Enter Administrator Portal
                  </button>
                </div>
              </div>
            ) : (
              <div>
                <div className="alert alert-info rounded-0 py-2 small">
                  All Administrator accounts require TOTP Multi-Factor Authentication before accessing administrative features.
                </div>
                {gateErr && <div className="alert alert-danger py-2 rounded-0">{gateErr}</div>}
                {!onboardMfaInfo ? (
                  <button
                    type="button"
                    className="btn cms-btn cms-btn-primary w-100"
                    disabled={gateBusy}
                    onClick={startAdminMfaSetup}
                  >
                    {gateBusy ? <CmsInlineSpinner label="Generating Secret..." /> : "Initialize Administrator TOTP Secret"}
                  </button>
                ) : (
                  <form onSubmit={completeAdminMfaSetup}>
                    <div className="mb-2 small">
                      1. Add this Secret Key to your authenticator app:
                      <div className="p-2 border bg-light mt-1">
                        <code className="user-select-all">{onboardMfaInfo.secret}</code>
                      </div>
                    </div>
                    <div className="mb-2 small text-break">
                      Provisioning URI: <code className="user-select-all">{onboardMfaInfo.provisioning_uri}</code>
                    </div>
                    <div className="mb-3">
                      <label className="form-label">2. Enter 6-Digit Verification Code</label>
                      <input
                        type="text"
                        className="form-control"
                        placeholder="6-digit code from authenticator"
                        value={onboardTotp}
                        onChange={(e) => setOnboardTotp(e.target.value)}
                        required
                        autoFocus
                      />
                    </div>
                    <button type="submit" className="btn cms-btn cms-btn-success w-100" disabled={gateBusy}>
                      {gateBusy ? <CmsInlineSpinner label="Verifying MFA..." /> : "Verify & Enable Administrator MFA"}
                    </button>
                  </form>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  const fallback = (
    <div className="cms-gate-wrapper">
      <CmsTopProgress active={true} />
      <div className="cms-gate-box p-3">
        <CmsSkeletonTable rows={4} cols={3} />
      </div>
    </div>
  );

    return (
      <>
        <ReauthModalHost />
        <Suspense fallback={fallback}>
          {activePortal === "STUDENT" && <StudentPortal user={user} onLogout={handleLogout} />}
          {activePortal === "FACULTY" && <FacultyPortal user={user} onLogout={handleLogout} onUserUpdated={setUser} />}
          {activePortal === "ADMIN" && <AdminPortal user={user} onLogout={handleLogout} onUserUpdated={setUser} />}
        </Suspense>
      </>
    );
  };

  return (
    <>
      {serverOffline && (
        <ServerOfflineScreen
          offlineInfo={serverOffline}
          onRecovered={() => {
            setServerOffline(null);
            if (!user || checking) {
              setChecking(true);
              bootstrapPortal().catch(() => {});
            }
          }}
        />
      )}
      <div
        style={serverOffline ? { display: "none" } : undefined}
        aria-hidden={Boolean(serverOffline)}
      >
        {renderPortalView()}
      </div>
    </>
  );
};

export default App;
