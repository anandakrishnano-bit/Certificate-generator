import React, { useCallback, useEffect, useState } from "react";
import { apiRequest, detectCurrentPortal, promptAndReauthenticate } from "../api/client";
import { CmsInlineSpinner } from "./CmsLoader";

interface BackupEntry {
  filename: string;
  size_bytes: number;
  size_kb?: number;
  created_at?: string;
}

interface ServerBackupManagerProps {
  mfaEnabled: boolean;
  onMessage?: (msg: string) => void;
  onError?: (err: string) => void;
}

export const ServerBackupManager: React.FC<ServerBackupManagerProps> = ({
  mfaEnabled,
  onMessage,
  onError,
}) => {
  const [backups, setBackups] = useState<BackupEntry[]>([]);
  const [coverageNote, setCoverageNote] = useState("");
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [localMsg, setLocalMsg] = useState("");
  const [localErr, setLocalErr] = useState("");

  const [restoreTarget, setRestoreTarget] = useState<string | null>(null);
  const [restorePhrase, setRestorePhrase] = useState("");
  const [clearPhrase, setClearPhrase] = useState("");

  const reportOk = (msg: string) => {
    setLocalErr("");
    setLocalMsg(msg);
    onMessage?.(msg);
  };

  const reportErr = (msg: string) => {
    setLocalMsg("");
    setLocalErr(msg);
    onError?.(msg);
  };

  const loadBackups = useCallback(async () => {
    setLoading(true);
    try {
      const res = await apiRequest<{
        results: BackupEntry[];
        covers?: string;
      }>("/api/admin/backups/");
      setBackups(res.results || []);
      if (res.covers) setCoverageNote(res.covers);
    } catch (e: any) {
      reportErr(e?.message || "Failed to fetch backup archives.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadBackups();
  }, [loadBackups]);

  const handleCreateBackup = async () => {
    setLocalErr("");
    setLocalMsg("");
    setBusy(true);
    try {
      try {
        const res = await apiRequest<any>("/api/admin/backups/", { method: "POST" });
        reportOk(`Encrypted backup created & verified: ${res.filename} (${res.file_count} protected items)`);
        await loadBackups();
      } catch (e: any) {
        if (e?.data?.reauth_required || e?.status === 403) {
          const ok = await promptAndReauthenticate("create encrypted full-server backup", mfaEnabled);
          if (!ok) return;
          const res = await apiRequest<any>("/api/admin/backups/", { method: "POST" });
          reportOk(`Encrypted backup created & verified: ${res.filename} (${res.file_count} protected items)`);
          await loadBackups();
        } else {
          throw e;
        }
      }
    } catch (e: any) {
      reportErr(e?.message || "Backup creation failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleVerifyBackup = async (filename: string) => {
    setBusy(true);
    try {
      const res = await apiRequest<any>(`/api/admin/backups/${encodeURIComponent(filename)}/verify/`, {
        method: "POST",
      });
      if (res.valid) {
        reportOk(`Backup ${filename} verified cleanly (${res.file_count} entries).`);
      } else {
        reportErr(`Verification failed for ${filename}: ${res.error || "invalid checksum"}`);
      }
    } catch (e: any) {
      reportErr(e?.message || `Failed to verify ${filename}.`);
    } finally {
      setBusy(false);
    }
  };

  const handleDownloadBackup = async (filename: string) => {
    setBusy(true);
    try {
      const attemptDownload = async () => {
        const resp = await fetch(`/api/admin/backups/${encodeURIComponent(filename)}/download/`, {
          credentials: "include",
          headers: { "X-CMS-Portal": detectCurrentPortal() },
        });
        if (resp.status === 403) {
          const errJson = await resp.json().catch(() => ({}));
          if (errJson?.reauth_required) {
            return { needsReauth: true as const };
          }
          throw new Error(errJson?.detail || "Download not authorized.");
        }
        if (!resp.ok) {
          throw new Error(`Backup download failed (HTTP ${resp.status}).`);
        }
        const blob = await resp.blob();
        const url = window.URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = filename;
        document.body.appendChild(a);
        a.click();
        a.remove();
        window.URL.revokeObjectURL(url);
        return { needsReauth: false as const };
      };

      const first = await attemptDownload();
      if (first.needsReauth) {
        const ok = await promptAndReauthenticate(`download encrypted backup ${filename}`, mfaEnabled);
        if (!ok) return;
        const second = await attemptDownload();
        if (second.needsReauth) {
          throw new Error("Re-authentication expired. Please retry download.");
        }
      }
      reportOk(`Downloaded encrypted backup archive ${filename}.`);
    } catch (e: any) {
      reportErr(e?.message || "Failed to download backup archive.");
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreBackup = async (filename: string) => {
    if (restorePhrase.trim() !== "RESTORE BACKUP") {
      reportErr("Type exact phrase 'RESTORE BACKUP' before restoring server data.");
      return;
    }
    setBusy(true);
    try {
      const ok = await promptAndReauthenticate(`restore server backup ${filename}`, mfaEnabled);
      if (!ok) return;
      const res = await apiRequest<any>(`/api/admin/backups/${encodeURIComponent(filename)}/restore/`, {
        method: "POST",
        body: JSON.stringify({ confirm_phrase: "RESTORE BACKUP" }),
      });
      setRestoreTarget(null);
      setRestorePhrase("");
      reportOk(
        `Restored ${res.restored_files} storage files (Database restored: ${res.db_restored ? "Yes" : "No"}) from ${filename}.`
      );
    } catch (e: any) {
      reportErr(e?.message || "Backup restoration failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleClearBackups = async (filename?: string) => {
    if (!filename && clearPhrase.trim() !== "CLEAR BACKUPS") {
      reportErr("Type exact confirmation phrase 'CLEAR BACKUPS' to clear saved backup archives.");
      return;
    }
    if (filename && !window.confirm(`Delete backup archive ${filename}? Live server data will NOT be touched.`)) {
      return;
    }
    setBusy(true);
    try {
      const ok = await promptAndReauthenticate(
        filename ? `delete backup archive ${filename}` : "clear all saved backup archives",
        mfaEnabled
      );
      if (!ok) return;
      const payload = filename
        ? { filename, confirm_phrase: "CLEAR BACKUPS" }
        : { clear_all: true, confirm_phrase: "CLEAR BACKUPS" };
      const res = await apiRequest<any>("/api/admin/backups/clear/", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setClearPhrase("");
      reportOk(res.detail || `Cleared ${res.deleted_count} backup archive(s).`);
      await loadBackups();
    } catch (e: any) {
      reportErr(e?.message || "Clearing backup archives failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="cms-box mb-3" data-testid="server-backup-manager">
      <div className="cms-box-header">
        <span>Full Encrypted Server Backup &amp; Archive Management ({backups.length})</span>
        <div className="d-flex flex-wrap gap-2">
          <button type="button" className="btn btn-sm btn-light cms-btn" onClick={loadBackups} disabled={loading || busy}>
            Refresh List
          </button>
          <button type="button" className="btn btn-sm btn-warning text-dark cms-btn fw-semibold" onClick={handleCreateBackup} disabled={busy}>
            {busy ? <CmsInlineSpinner label="Working..." /> : "Create Encrypted Backup"}
          </button>
        </div>
      </div>
      <div className="cms-box-body bg-white">
        <p className="small text-muted mb-2">
          {coverageNote ||
            "Captures all database tables entered by Admin & Faculty (workbooks, student records, events, certificate types, questions, templates, requests, approvals, issued certificates, accounts, faculty permissions, and audit logs) alongside encrypted files in private storage."}
        </p>

        {localMsg && <div className="alert alert-success py-2 rounded-0 small">{localMsg}</div>}
        {localErr && <div className="alert alert-danger py-2 rounded-0 small">{localErr}</div>}

        <div className="table-responsive mb-3">
          <table className="cms-data-table mb-0">
            <thead>
              <tr>
                <th>Backup Archive</th>
                <th>Created</th>
                <th>Size</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {loading && backups.length === 0 ? (
                <tr>
                  <td colSpan={4} className="text-muted">Loading backups...</td>
                </tr>
              ) : backups.length === 0 ? (
                <tr>
                  <td colSpan={4} className="text-muted">
                    No encrypted backup archives saved yet. Click "Create Encrypted Backup" above to back up all server data.
                  </td>
                </tr>
              ) : (
                backups.map((b) => (
                  <tr key={b.filename}>
                    <td><code>{b.filename}</code></td>
                    <td className="small">{b.created_at ? b.created_at.slice(0, 19).replace("T", " ") + " UTC" : "-"}</td>
                    <td className="small">{b.size_kb ?? Math.round(b.size_bytes / 1024)} KB</td>
                    <td>
                      <div className="d-flex flex-wrap gap-1">
                        <button
                          type="button"
                          className="btn btn-sm cms-btn btn-outline-secondary py-0"
                          disabled={busy}
                          onClick={() => handleVerifyBackup(b.filename)}
                        >
                          Verify
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm cms-btn btn-outline-primary py-0"
                          disabled={busy}
                          onClick={() => handleDownloadBackup(b.filename)}
                        >
                          Download
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm cms-btn btn-outline-success py-0"
                          disabled={busy}
                          onClick={() => {
                            setRestoreTarget((cur) => (cur === b.filename ? null : b.filename));
                            setRestorePhrase("");
                          }}
                        >
                          Restore
                        </button>
                        <button
                          type="button"
                          className="btn btn-sm cms-btn btn-outline-danger py-0"
                          disabled={busy}
                          onClick={() => handleClearBackups(b.filename)}
                        >
                          Delete
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {restoreTarget && (
          <div className="p-2 border border-warning bg-light mb-3">
            <div className="small fw-semibold mb-1">
              Restore Database &amp; Private Storage from <code>{restoreTarget}</code>
            </div>
            <div className="d-flex flex-wrap gap-2 align-items-center">
              <input
                type="text"
                className="form-control form-control-sm"
                style={{ maxWidth: 220 }}
                placeholder="Type RESTORE BACKUP"
                value={restorePhrase}
                onChange={(e) => setRestorePhrase(e.target.value)}
              />
              <button
                type="button"
                className="btn btn-sm cms-btn cms-btn-success"
                disabled={busy}
                onClick={() => handleRestoreBackup(restoreTarget)}
              >
                Confirm Restore
              </button>
              <button
                type="button"
                className="btn btn-sm cms-btn btn-outline-secondary"
                onClick={() => {
                  setRestoreTarget(null);
                  setRestorePhrase("");
                }}
              >
                Cancel
              </button>
            </div>
          </div>
        )}

        <div className="p-2 border bg-white" style={{ borderLeft: "3px solid var(--cms-amber)", borderRadius: "2px" }}>
          <div className="small fw-bold mb-1">Clear Saved Backups Separately</div>
          <div className="small text-muted mb-2">
            Backups are preserved independently when you erase server data. Use this separate control if you want to remove stored <code>.ucbak</code> backup archives without touching live server data.
          </div>
          <div className="d-flex flex-wrap gap-2 align-items-center">
            <input
              type="text"
              className="form-control form-control-sm"
              style={{ maxWidth: 220 }}
              placeholder="Type CLEAR BACKUPS"
              value={clearPhrase}
              onChange={(e) => setClearPhrase(e.target.value)}
            />
            <button
              type="button"
              className="btn btn-sm cms-btn cms-btn-warning text-dark fw-semibold"
              disabled={busy || backups.length === 0}
              onClick={() => handleClearBackups()}
            >
              Clear All Backups ({backups.length})
            </button>
          </div>
        </div>
      </div>
    </div>
  );
};
