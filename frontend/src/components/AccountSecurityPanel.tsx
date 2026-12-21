import React, { useCallback, useEffect, useState } from "react";
import { apiRequest, PortalUser } from "../api/client";
import { CmsInlineSpinner } from "./CmsLoader";

interface AccountSecurityPanelProps {
  user: PortalUser;
  onUserUpdated: (user: PortalUser) => void;
  onMessage?: (msg: string) => void;
  onError?: (err: string) => void;
}

export const AccountSecurityPanel: React.FC<AccountSecurityPanelProps> = ({
  user,
  onUserUpdated,
  onMessage,
  onError,
}) => {
  // Password change state
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [pwBusy, setPwBusy] = useState(false);

  // MFA enrollment / rotation / disable state
  const [mfaInfo, setMfaInfo] = useState<{ secret: string; provisioning_uri: string; rotating?: boolean } | null>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [mfaBusy, setMfaBusy] = useState(false);

  // Explicit verification state for sensitive MFA actions (rotation, backup-code regeneration, faculty disable)
  const [verifyAction, setVerifyAction] = useState<"rotate" | "backup" | "disable" | null>(null);
  const [verifyPassword, setVerifyPassword] = useState("");
  const [verifyMfaCode, setVerifyMfaCode] = useState("");
  const [verifyAsBackup, setVerifyAsBackup] = useState(false);

  // Backup recovery codes state (shown strictly once when generated, cleared on unmount or acknowledge)
  const [backupMeta, setBackupMeta] = useState<{ remaining_count: number; used_count: number }>({
    remaining_count: user.mfa_backup_codes_remaining ?? 0,
    used_count: 0,
  });
  const [generatedBackupCodes, setGeneratedBackupCodes] = useState<string[]>([]);

  // Active sessions state
  const [sessions, setSessions] = useState<any[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(false);

  const [localMsg, setLocalMsg] = useState("");
  const [localErr, setLocalErr] = useState("");

  const notifyOk = (m: string) => {
    setLocalErr("");
    setLocalMsg(m);
    onMessage?.(m);
  };
  const notifyErr = (e: string) => {
    setLocalMsg("");
    setLocalErr(e);
    onError?.(e);
  };

  const loadSecurityMetadata = useCallback(async () => {
    setSessionsLoading(true);
    try {
      const [bcRes, sessRes] = await Promise.all([
        user.role === "ADMIN"
          ? apiRequest<{ remaining_count: number; used_count: number }>("/api/auth/mfa/backup-codes/").catch(() => null)
          : Promise.resolve(null),
        apiRequest<{ results: any[] }>("/api/auth/sessions/").catch(() => null),
      ]);
      if (bcRes) {
        setBackupMeta({ remaining_count: bcRes.remaining_count ?? 0, used_count: bcRes.used_count ?? 0 });
      }
      if (sessRes) {
        setSessions(sessRes.results || []);
      }
    } finally {
      setSessionsLoading(false);
    }
  }, [user.role]);

  useEffect(() => {
    loadSecurityMetadata();
    return () => {
      // Never retain plaintext one-time backup codes after leaving the security panel
      setGeneratedBackupCodes([]);
      setMfaInfo(null);
      setVerifyPassword("");
      setVerifyMfaCode("");
    };
  }, [loadSecurityMetadata]);

  const clearVerifyPrompt = () => {
    setVerifyAction(null);
    setVerifyPassword("");
    setVerifyMfaCode("");
    setVerifyAsBackup(false);
  };

  const buildReauthPayload = () => {
    const trimmed = verifyMfaCode.trim();
    const payload: Record<string, string> = { password: verifyPassword };
    if (verifyAsBackup || trimmed.includes("-")) {
      payload.backup_code = trimmed;
    } else {
      payload.totp_code = trimmed;
    }
    return payload;
  };

  const handlePasswordChange = async (e: React.FormEvent) => {
    e.preventDefault();
    setLocalErr("");
    setLocalMsg("");
    if (newPassword !== confirmPassword) {
      notifyErr("New password and confirmation password do not match.");
      return;
    }
    setPwBusy(true);
    try {
      const res = await apiRequest<{ detail: string; user: PortalUser }>("/api/auth/change-password/", {
        method: "POST",
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
      });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      if (res.user) onUserUpdated(res.user);
      notifyOk(res.detail || "Password updated and all other active sessions signed out.");
      await loadSecurityMetadata();
    } catch (err: any) {
      notifyErr(err?.message || "Unable to update password.");
    } finally {
      setPwBusy(false);
    }
  };

  const handleInitMfaSetup = async (withReauth = false) => {
    setMfaBusy(true);
    setLocalErr("");
    try {
      const payload = withReauth ? buildReauthPayload() : {};
      const res = await apiRequest<{ secret: string; provisioning_uri: string; rotating?: boolean }>("/api/auth/mfa/setup/", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setMfaInfo(res);
      setMfaCode("");
      clearVerifyPrompt();
      notifyOk(
        res.rotating
          ? "Pending authenticator secret initialized. Your existing authenticator stays active until you verify the new 6-digit code."
          : "TOTP authenticator secret initialized. Add it to your authenticator app and verify with a 6-digit code."
      );
    } catch (err: any) {
      notifyErr(err?.message || "Unable to initialize MFA setup.");
    } finally {
      setMfaBusy(false);
    }
  };

  const handleVerifyAndEnableMfa = async (e: React.FormEvent) => {
    e.preventDefault();
    setMfaBusy(true);
    setLocalErr("");
    try {
      const res = await apiRequest<{ detail: string; user: PortalUser; backup_codes?: string[] }>("/api/auth/mfa/enable/", {
        method: "POST",
        body: JSON.stringify({ code: mfaCode }),
      });
      setMfaInfo(null);
      setMfaCode("");
      if (res.backup_codes && res.backup_codes.length > 0) {
        setGeneratedBackupCodes(res.backup_codes);
      }
      if (res.user) onUserUpdated(res.user);
      notifyOk(res.detail || "TOTP MFA verified and active. Other sessions have been signed out.");
      await loadSecurityMetadata();
    } catch (err: any) {
      notifyErr(err?.message || "Invalid verification code.");
    } finally {
      setMfaBusy(false);
    }
  };

  const handleVerifiedSecurityAction = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!verifyAction) return;
    if (verifyAction === "rotate") {
      await handleInitMfaSetup(true);
      return;
    }
    setMfaBusy(true);
    setLocalErr("");
    try {
      const payload = buildReauthPayload();
      if (verifyAction === "backup") {
        const res = await apiRequest<{ backup_codes: string[]; remaining_count: number }>("/api/auth/mfa/backup-codes/", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        setGeneratedBackupCodes(res.backup_codes || []);
        clearVerifyPrompt();
        notifyOk("Generated 8 new single-use backup recovery codes. Save them now — they cannot be viewed again. Other sessions signed out.");
        await loadSecurityMetadata();
      } else if (verifyAction === "disable") {
        const res = await apiRequest<{ detail: string; user: PortalUser }>("/api/auth/mfa/disable/", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        setGeneratedBackupCodes([]);
        setMfaInfo(null);
        clearVerifyPrompt();
        if (res.user) onUserUpdated(res.user);
        notifyOk(res.detail || "Optional MFA disabled and other sessions signed out.");
        await loadSecurityMetadata();
      }
    } catch (err: any) {
      notifyErr(err?.message || "Verification failed.");
    } finally {
      setMfaBusy(false);
    }
  };

  const handleRevokeOtherSessions = async () => {
    setMfaBusy(true);
    setLocalErr("");
    try {
      const res = await apiRequest<{ revoked_sessions: number }>("/api/auth/sessions/revoke-others/", { method: "POST" });
      notifyOk(`Signed out ${res.revoked_sessions ?? 0} other active session(s).`);
      await loadSecurityMetadata();
    } catch (err: any) {
      notifyErr(err?.message || "Failed to revoke other sessions.");
    } finally {
      setMfaBusy(false);
    }
  };

  const isAdmin = user.role === "ADMIN";

  return (
    <div>
      {localMsg && <div className="alert alert-success rounded-0 py-2">{localMsg}</div>}
      {localErr && <div className="alert alert-danger rounded-0 py-2">{localErr}</div>}

      {/* Security Summary */}
      <div className="cms-box">
        <div className="cms-box-header">
          <span>Account Security Overview</span>
          {isAdmin ? (
            <span className={`cms-badge ${user.mfa_enabled ? "cms-badge-ok" : "cms-badge-warn"}`}>
              {user.mfa_enabled ? "TOTP MFA Enabled" : "MFA Not Enabled"}
            </span>
          ) : (
            <span className="cms-badge cms-badge-info">ID &amp; Password Login</span>
          )}
        </div>
        <div className="cms-box-body">
          <div className="row g-2 small">
            <div className={isAdmin ? "col-12 col-md-4" : "col-12 col-md-6"}>
              <div className="text-muted">Account</div>
              <div className="fw-semibold">{user.full_name || user.username} (<code>{user.username}</code>)</div>
            </div>
            <div className={isAdmin ? "col-12 col-md-4" : "col-12 col-md-6"}>
              <div className="text-muted">Authentication Policy</div>
              <div>
                {isAdmin ? (
                  <span className="cms-badge cms-badge-ok">Mandatory TOTP MFA for Administrators</span>
                ) : (
                  <span className="cms-badge cms-badge-info">Staff ID &amp; Password (No Secondary Auth)</span>
                )}
              </div>
            </div>
            {isAdmin && (
              <div className="col-12 col-md-4">
                <div className="text-muted">Unused Recovery Codes</div>
                <div className="fw-semibold">{backupMeta.remaining_count} remaining</div>
              </div>
            )}
          </div>
        </div>
      </div>

      <div className="row g-3">
        {/* Change Password */}
        <div className={isAdmin ? "col-12 col-xl-5" : "col-12"}>
          <div className="cms-box h-100">
            <div className="cms-box-header">
              <span>Change Account Password</span>
            </div>
            <div className="cms-box-body">
              <p className="small text-muted">
                Passwords use Argon2id hashing and must be at least 8 characters. Changing your password
                rotates your current session and automatically revokes all other active sessions.
              </p>
              <form onSubmit={handlePasswordChange}>
                <div className="mb-2">
                  <label className="form-label">Current Password</label>
                  <input
                    type="password"
                    className="form-control"
                    value={currentPassword}
                    onChange={(e) => setCurrentPassword(e.target.value)}
                    required
                  />
                </div>
                <div className="mb-2">
                  <label className="form-label">New Password (min 8 characters)</label>
                  <input
                    type="password"
                    className="form-control"
                    value={newPassword}
                    onChange={(e) => setNewPassword(e.target.value)}
                    minLength={8}
                    required
                  />
                </div>
                <div className="mb-3">
                  <label className="form-label">Confirm New Password</label>
                  <input
                    type="password"
                    className="form-control"
                    value={confirmPassword}
                    onChange={(e) => setConfirmPassword(e.target.value)}
                    minLength={8}
                    required
                  />
                </div>
                <button type="submit" className="btn cms-btn cms-btn-primary" disabled={pwBusy}>
                  {pwBusy ? <CmsInlineSpinner label="Updating..." /> : "Update Password & Sign Out Other Sessions"}
                </button>
              </form>
            </div>
          </div>
        </div>

        {/* TOTP MFA Management (Administrators only) */}
        {isAdmin && (
        <div className="col-12 col-xl-7">
          <div className="cms-box h-100">
            <div className="cms-box-header">
              <span>Multi-Factor Authentication (TOTP)</span>
            </div>
            <div className="cms-box-body">
              <p className="mb-2">
                MFA Status: <strong>{user.mfa_enabled ? "Enabled & Protected" : "Not Enabled"}</strong>
              </p>

              {!user.mfa_enabled && !mfaInfo && (
                <button
                  type="button"
                  className="btn cms-btn cms-btn-primary mb-2"
                  disabled={mfaBusy}
                  onClick={() => handleInitMfaSetup(false)}
                >
                  {mfaBusy ? <CmsInlineSpinner label="Initializing..." /> : "Initialize MFA Secret"}
                </button>
              )}

              {user.mfa_enabled && !mfaInfo && (
                <div className="d-flex flex-wrap gap-2 mb-3 align-items-center">
                  <button
                    type="button"
                    className="btn btn-sm cms-btn btn-outline-primary"
                    onClick={() => {
                      clearVerifyPrompt();
                      setVerifyAction("rotate");
                    }}
                  >
                    Rotate Authenticator Secret
                  </button>
                  {isAdmin ? (
                    <span className="small text-muted">
                      Mandatory TOTP MFA is enforced on the backend for all Administrators and cannot be disabled.
                    </span>
                  ) : (
                    <button
                      type="button"
                      className="btn btn-sm cms-btn btn-outline-danger"
                      onClick={() => {
                        clearVerifyPrompt();
                        setVerifyAction("disable");
                      }}
                    >
                      Disable Optional MFA
                    </button>
                  )}
                </div>
              )}

              {mfaInfo && (
                <form onSubmit={handleVerifyAndEnableMfa} className="p-2 border bg-light mb-3">
                  <div className="small fw-semibold mb-1">
                    {mfaInfo.rotating
                      ? "Step 1: Add the NEW TOTP key to your authenticator app (old authenticator remains active until verified)"
                      : "Step 1: Add this TOTP secret key to your authenticator app"}
                  </div>
                  <div className="mb-1 small">
                    Secret Key: <code className="user-select-all">{mfaInfo.secret}</code>
                  </div>
                  <div className="mb-2 small text-break">
                    Provisioning URI: <code className="user-select-all">{mfaInfo.provisioning_uri}</code>
                  </div>
                  <div className="d-flex flex-wrap gap-2 align-items-center">
                    <input
                      type="text"
                      className="form-control"
                      style={{ maxWidth: 220 }}
                      placeholder="Enter 6-digit code"
                      value={mfaCode}
                      onChange={(e) => setMfaCode(e.target.value)}
                      required
                    />
                    <button type="submit" className="btn cms-btn cms-btn-success" disabled={mfaBusy}>
                      {mfaBusy ? <CmsInlineSpinner label="Verifying..." /> : mfaInfo.rotating ? "Verify & Complete Rotation" : "Verify & Enable MFA"}
                    </button>
                    <button
                      type="button"
                      className="btn cms-btn btn-outline-secondary"
                      onClick={() => {
                        setMfaInfo(null);
                        setMfaCode("");
                      }}
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              )}

              <hr />
              <div className="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-2">
                <div>
                  <h6 className="mb-0 fw-bold">TOTP Backup Recovery Codes</h6>
                  <div className="small text-muted">
                    {backupMeta.remaining_count} unused code(s) remaining. Codes are Argon2-hashed on the server and cannot be viewed after generation.
                  </div>
                </div>
                <button
                  type="button"
                  className="btn cms-btn btn-outline-secondary"
                  disabled={!user.mfa_enabled}
                  onClick={() => {
                    clearVerifyPrompt();
                    setVerifyAction("backup");
                  }}
                >
                  {backupMeta.remaining_count > 0 ? "Regenerate 8 Backup Codes" : "Generate 8 Single-Use Backup Codes"}
                </button>
              </div>

              {verifyAction && (
                <form onSubmit={handleVerifiedSecurityAction} className="p-2 border border-warning bg-light mt-2 mb-2">
                  <div className="small fw-semibold mb-2">
                    Re-authentication required to{" "}
                    {verifyAction === "rotate"
                      ? "rotate your MFA authenticator secret"
                      : verifyAction === "disable"
                      ? "disable optional MFA"
                      : "generate new single-use backup recovery codes (replaces unused codes and revokes other sessions)"}
                    :
                  </div>
                  <div className="row g-2 align-items-end">
                    <div className="col-12 col-md-5">
                      <label className="form-label small mb-1">Current Password</label>
                      <input
                        type="password"
                        className="form-control form-control-sm"
                        value={verifyPassword}
                        onChange={(e) => setVerifyPassword(e.target.value)}
                        required
                      />
                    </div>
                    <div className="col-12 col-md-4">
                      <label className="form-label small mb-1">
                        {verifyAsBackup ? "Backup Code" : "Current 6-Digit MFA Code"}
                      </label>
                      <input
                        type="text"
                        className="form-control form-control-sm"
                        placeholder={verifyAsBackup ? "XXXX-XXXX" : "6-digit code"}
                        value={verifyMfaCode}
                        onChange={(e) => setVerifyMfaCode(e.target.value)}
                        required
                      />
                    </div>
                    <div className="col-12 col-md-3 d-flex gap-1">
                      <button type="submit" className="btn btn-sm cms-btn cms-btn-primary" disabled={mfaBusy}>
                        Confirm
                      </button>
                      <button type="button" className="btn btn-sm cms-btn btn-outline-secondary" onClick={clearVerifyPrompt}>
                        Cancel
                      </button>
                    </div>
                  </div>
                  <div className="mt-1">
                    <button
                      type="button"
                      className="btn btn-link btn-sm p-0 text-decoration-none"
                      onClick={() => setVerifyAsBackup((v) => !v)}
                    >
                      {verifyAsBackup ? "Use 6-digit authenticator code instead" : "Lost authenticator? Use an existing backup code"}
                    </button>
                  </div>
                </form>
              )}

              {generatedBackupCodes.length > 0 && (
                <div className="mt-2 p-2 border border-warning bg-warning-subtle">
                  <div className="small fw-bold mb-1">
                    Save These Recovery Codes Now — Displayed Once Only
                  </div>
                  <div className="small text-muted mb-2">
                    Store these codes offline. For your security, they cannot be retrieved in plaintext after closing this message.
                  </div>
                  <div className="p-2 bg-white border mb-2">
                    <code className="user-select-all">{generatedBackupCodes.join("  |  ")}</code>
                  </div>
                  <div className="d-flex flex-wrap gap-2">
                    <button
                      type="button"
                      className="btn btn-sm cms-btn btn-outline-dark"
                      onClick={() => {
                        navigator.clipboard?.writeText(generatedBackupCodes.join("\n"));
                        notifyOk("Recovery codes copied to clipboard.");
                      }}
                    >
                      Copy Codes
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm cms-btn cms-btn-success"
                      onClick={() => setGeneratedBackupCodes([])}
                    >
                      I Have Saved These Codes (Hide)
                    </button>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
        )}
      </div>

      {/* Active Sessions */}
      <div className="cms-box mt-3">
        <div className="cms-box-header">
          <span>Active Sessions ({sessions.length})</span>
          <button
            type="button"
            className="btn btn-sm cms-btn btn-outline-danger"
            disabled={mfaBusy || sessions.length <= 1}
            onClick={handleRevokeOtherSessions}
          >
            Sign Out All Other Sessions
          </button>
        </div>
        <div className="cms-box-body p-0">
          {sessionsLoading ? (
            <div className="p-3 small text-muted">Loading active sessions...</div>
          ) : sessions.length === 0 ? (
            <div className="p-3 small text-muted">Only your current session is active.</div>
          ) : (
            <div className="table-responsive">
              <table className="table table-sm cms-table mb-0">
                <thead>
                  <tr>
                    <th>IP Address</th>
                    <th>Client</th>
                    <th>Last Active</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {sessions.map((s) => (
                    <tr key={s.id}>
                      <td><code>{s.ip_address}</code></td>
                      <td className="small text-break">{s.user_agent}</td>
                      <td className="small">{s.last_seen_at?.slice(0, 19).replace("T", " ")}</td>
                      <td>
                        {s.is_current ? (
                          <span className="cms-badge cms-badge-ok">Current Session</span>
                        ) : (
                          <span className="cms-badge cms-badge-info">Active</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
