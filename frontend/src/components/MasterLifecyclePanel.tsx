import React, { useCallback, useEffect, useState } from "react";
import { apiRequest, promptAndReauthenticate } from "../api/client";
import { PaginationControls } from "./PaginationControls";
import { CmsInlineSpinner, CmsSkeletonTable } from "./CmsLoader";
import { ServerBackupManager } from "./ServerBackupManager";

type RetentionSectionTab = "active" | "archived" | "policy" | "restore" | "permanent" | "wipe";

export const MasterLifecyclePanel: React.FC<{ mfaEnabled?: boolean; onPortalConfigUpdated?: () => void }> = ({
  mfaEnabled = true,
  onPortalConfigUpdated,
}) => {
  const [sectionTab, setSectionTab] = useState<RetentionSectionTab>("active");

  const [records, setRecords] = useState<any[]>([]);
  const [facets, setFacets] = useState<any>({ batches: [], graduation_years: [], departments: [], counts: {} });
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);

  const [activeWorkbooks, setActiveWorkbooks] = useState<any[]>([]);
  const [deletedWorkbooks, setDeletedWorkbooks] = useState<any[]>([]);

  // Filters
  const [batchFilter, setBatchFilter] = useState("");
  const [gradYearFilter, setGradYearFilter] = useState("");
  const [deptFilter, setDeptFilter] = useState("");
  const [searchQ, setSearchQ] = useState("");
  const [regNosInput, setRegNosInput] = useState("");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);

  // Policy & Portal config
  const [policy, setPolicy] = useState<any>({
    retention_years: 5,
    archive_before_delete: true,
    block_delete_with_pending_requests: true,
    block_delete_with_issued_certificates: true,
    auto_deactivate_archived_students: true,
  });
  const [portalCfg, setPortalCfg] = useState<any>({
    institution_name: "CMS — Certificate Management System",
    institution_code: "",
    default_department_code: "",
    default_numbering_pattern: "{prefix}/{department}/{event_code}/{year} {serial}",
  });

  // Preview & execution state
  const [reason, setReason] = useState("");
  const [previewData, setPreviewData] = useState<any>(null);
  const [previewOp, setPreviewOp] = useState<"archive" | "restore" | "permanent_delete">("archive");
  const [confirmCountInput, setConfirmCountInput] = useState("");
  const [confirmPhrase, setConfirmPhrase] = useState("");

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [purgeTargetWb, setPurgeTargetWb] = useState<any>(null);
  const [purgePhraseInput, setPurgePhraseInput] = useState("");

  // Wipe all data except users, faculty powers, and backups state
  const [eraseSwitchArmed, setEraseSwitchArmed] = useState(false);
  const [wipeStudentAccounts, setWipeStudentAccounts] = useState(true);
  const [wipePreview, setWipePreview] = useState<any>(null);
  const [wipeConfirmPhrase, setWipeConfirmPhrase] = useState("");
  const [wipeReason, setWipeReason] = useState("");
  const [wipeReauthRequired, setWipeReauthRequired] = useState(false);
  const [wipePassword, setWipePassword] = useState("");
  const [wipeTotpCode, setWipeTotpCode] = useState("");

  const effectiveStatusFilter =
    sectionTab === "active"
      ? "active"
      : sectionTab === "archived" || sectionTab === "restore" || sectionTab === "permanent"
      ? "archived"
      : "all";

  const loadData = useCallback(async () => {
    setLoading(true);
    setErr("");
    try {
      const qs = new URLSearchParams();
      qs.set("page", String(page));
      qs.set("page_size", "20");
      qs.set("status", effectiveStatusFilter);
      if (batchFilter) qs.set("batch", batchFilter);
      if (gradYearFilter) qs.set("graduation_year", gradYearFilter);
      if (deptFilter) qs.set("department", deptFilter);
      if (searchQ.trim()) qs.set("q", searchQ.trim());
      if (regNosInput.trim()) qs.set("reg_nos", regNosInput.trim());

      const [recRes, polRes, cfgRes, wbRes] = await Promise.all([
        apiRequest<any>(`/api/admin/master-records/?${qs.toString()}`),
        apiRequest<any>("/api/admin/retention-policy/"),
        apiRequest<any>("/api/admin/portal-config/"),
        apiRequest<any>("/api/admin/workbooks/?include_deleted=true"),
      ]);
      setRecords(recRes.results || []);
      setTotal(recRes.total || 0);
      setFacets(recRes.facets || { batches: [], graduation_years: [], departments: [], counts: {} });
      setPolicy(polRes);
      setPortalCfg(cfgRes);
      setActiveWorkbooks(wbRes.active_workbooks || []);
      setDeletedWorkbooks(wbRes.deleted_workbooks || []);
    } catch (e: any) {
      setErr(e?.message || "Failed to load retention and dataset lifecycle data.");
    } finally {
      setLoading(false);
    }
  }, [page, effectiveStatusFilter, batchFilter, gradYearFilter, deptFilter, searchQ, regNosInput]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const buildFiltersPayload = (statusOverride?: string) => {
    const regs = regNosInput
      .split(/[\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    return {
      status: statusOverride || effectiveStatusFilter,
      batch: batchFilter,
      graduation_year: gradYearFilter || null,
      department: deptFilter,
      q: searchQ.trim(),
      registration_numbers: regs,
      student_ids: selectedIds,
    };
  };

  const runPreview = async (op: "archive" | "restore" | "permanent_delete") => {
    setErr("");
    setMsg("");
    setPreviewData(null);
    setPreviewOp(op);
    setConfirmCountInput("");
    setConfirmPhrase("");
    const filters = buildFiltersPayload(op === "archive" ? "active" : "archived");
    if (
      !filters.batch &&
      !filters.graduation_year &&
      !filters.department &&
      !filters.q &&
      filters.registration_numbers.length === 0 &&
      filters.student_ids.length === 0
    ) {
      setErr("Choose at least one filter (Batch, Graduation Year, Department, Search, or individual student checkboxes) before checking impact.");
      return;
    }
    setBusy(true);
    try {
      const res = await apiRequest<any>("/api/admin/master-records/lifecycle/", {
        method: "POST",
        body: JSON.stringify({
          operation: op,
          dry_run: true,
          filters,
        }),
      });
      setPreviewData(res);
    } catch (e: any) {
      setErr(e?.message || "Impact preview failed.");
    } finally {
      setBusy(false);
    }
  };

  const executeLifecycle = async () => {
    if (!previewData) return;
    setErr("");
    setMsg("");
    if (!reason.trim()) {
      setErr("Please enter a short reason for the institutional audit trail.");
      return;
    }
    const expCount = Number(confirmCountInput);
    if (Number.isNaN(expCount) || expCount !== previewData.summary?.eligible_count) {
      setErr(`Confirmation count mismatch: type ${previewData.summary?.eligible_count} to confirm affected student records.`);
      return;
    }
    if (previewOp === "permanent_delete") {
      if (confirmPhrase !== "PERMANENTLY DELETE") {
        setErr("Type exact phrase 'PERMANENTLY DELETE' before confirming permanent deletion.");
        return;
      }
      try {
        const ok = await promptAndReauthenticate("permanently delete master student records", true);
        if (!ok) return;
      } catch (e: any) {
        setErr(e?.message || "Re-authentication failed.");
        return;
      }
    }

    setBusy(true);
    try {
      const res = await apiRequest<any>("/api/admin/master-records/lifecycle/", {
        method: "POST",
        body: JSON.stringify({
          operation: previewOp,
          dry_run: false,
          filters: buildFiltersPayload(previewOp === "archive" ? "active" : "archived"),
          reason: reason.trim(),
          expected_eligible_count: expCount,
          confirm_phrase: confirmPhrase,
        }),
      });
      setMsg(
        `Completed '${previewOp.replace("_", " ")}': ${res.affected_count} student record(s) updated, ${res.skipped_count} protected/skipped. Original Excel files remain untouched (Audit ID: ${res.audit_log_id}).`
      );
      setPreviewData(null);
      setSelectedIds([]);
      setReason("");
      setConfirmCountInput("");
      setConfirmPhrase("");
      await loadData();
    } catch (e: any) {
      setErr(e?.message || "Lifecycle action failed.");
    } finally {
      setBusy(false);
    }
  };

  const handleRestoreWorkbook = async (wb: any) => {
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const res = await apiRequest<any>(`/api/admin/workbooks/${wb.id}/restore/`, { method: "POST" });
      setMsg(res.detail || `Restored dataset '${wb.original_filename}'.`);
      await loadData();
    } catch (e: any) {
      setErr(e?.message || "Failed to restore Excel dataset.");
    } finally {
      setBusy(false);
    }
  };

  const handlePurgeWorkbook = async (wb: any) => {
    if (purgePhraseInput.trim() !== "PERMANENTLY DELETE") {
      setErr("Type exact confirmation phrase 'PERMANENTLY DELETE' before purging the Excel dataset.");
      return;
    }
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      const ok = await promptAndReauthenticate("permanently purge Excel dataset", true);
      if (!ok) {
        setBusy(false);
        return;
      }
      const res = await apiRequest<any>(`/api/admin/workbooks/${wb.id}/?permanent=true`, {
        method: "DELETE",
        body: JSON.stringify({ confirm_phrase: "PERMANENTLY DELETE", reason: "Permanent purge from Retention Management" }),
      });
      setPurgeTargetWb(null);
      setPurgePhraseInput("");
      setMsg(res.detail || `Permanently purged '${wb.original_filename}'.`);
      await loadData();
    } catch (e: any) {
      setErr(e?.message || "Permanent dataset purge failed.");
    } finally {
      setBusy(false);
    }
  };

  const savePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      await apiRequest("/api/admin/retention-policy/", {
        method: "PUT",
        body: JSON.stringify(policy),
      });
      setMsg("Data retention periods and safety rules saved.");
      await loadData();
    } catch (ex: any) {
      setErr(ex?.message || "Failed to save retention settings.");
    } finally {
      setBusy(false);
    }
  };

  const savePortalConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setErr("");
    setMsg("");
    try {
      await apiRequest("/api/admin/portal-config/", {
        method: "PUT",
        body: JSON.stringify(portalCfg),
      });
      setMsg("Institution naming and certificate numbering defaults saved.");
      onPortalConfigUpdated?.();
      await loadData();
    } catch (ex: any) {
      setErr(ex?.message || "Failed to save portal defaults.");
    } finally {
      setBusy(false);
    }
  };

  const previewFullWipe = async () => {
    setBusy(true);
    setErr("");
    setMsg("");
    setWipePreview(null);
    setWipeConfirmPhrase("");
    try {
      const res = await apiRequest<any>("/api/admin/master-records/wipe-all/", {
        method: "POST",
        body: JSON.stringify({
          dry_run: true,
          wipe_student_accounts: wipeStudentAccounts,
        }),
      });
      setWipePreview(res);
    } catch (ex: any) {
      setErr(ex?.message || "Failed to inspect data wipe impact.");
    } finally {
      setBusy(false);
    }
  };

  const executeFullWipe = async () => {
    if (!wipePreview) return;
    setErr("");
    setMsg("");
    if (!wipeReason.trim()) {
      setErr("Enter an audit trail reason before wiping all operational data.");
      return;
    }
    if (wipeConfirmPhrase.trim() !== "WIPE ALL DATA") {
      setErr("Type exact phrase 'WIPE ALL DATA' to confirm full reset.");
      return;
    }
    if (!window.confirm("This will permanently wipe all certificates, templates, events, requests, workbooks, and student records while preserving Faculty & Administrator accounts. Continue?")) {
      return;
    }
    setBusy(true);
    try {
      if (wipePassword) {
        const reauthPayload: Record<string, string> = { password: wipePassword };
        if (mfaEnabled) {
          const trimmedCode = wipeTotpCode.trim();
          if (!trimmedCode) {
            setErr("Enter your 6-digit TOTP Authenticator Code or Backup Recovery Code.");
            setBusy(false);
            return;
          }
          if (trimmedCode.includes("-") || !/^\d{6}$/.test(trimmedCode)) {
            reauthPayload.backup_code = trimmedCode;
          } else {
            reauthPayload.totp_code = trimmedCode;
          }
        }
        await apiRequest("/api/auth/reauthenticate/", {
          method: "POST",
          body: JSON.stringify(reauthPayload),
        });
      }
      const res = await apiRequest<any>("/api/admin/master-records/wipe-all/", {
        method: "POST",
        body: JSON.stringify({
          dry_run: false,
          wipe_student_accounts: wipeStudentAccounts,
          confirm_phrase: wipeConfirmPhrase.trim(),
          reason: wipeReason.trim(),
        }),
      });
      setMsg(res.detail || "All operational data wiped while preserving user accounts.");
      setWipePreview(null);
      setWipeConfirmPhrase("");
      setWipeReason("");
      setEraseSwitchArmed(false);
      setWipeReauthRequired(false);
      setWipePassword("");
      setWipeTotpCode("");
      onPortalConfigUpdated?.();
      await loadData();
    } catch (ex: any) {
      if (ex?.data?.reauth_required) {
        setWipeReauthRequired(true);
        setErr(
          ex?.message ||
            "Elevated re-authentication required. Enter your current password and MFA code below and click Execute Wipe All Data again."
        );
      } else {
        setErr(ex?.message || "Data wipe failed.");
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {err && <div className="alert alert-danger rounded-0 py-2">{err}</div>}
      {msg && <div className="alert alert-success rounded-0 py-2">{msg}</div>}

      {/* Summary KPIs */}
      <div className="cms-kpi-grid mb-3">
        <div className="cms-kpi-card ok">
          <div className="cms-kpi-label">Active Student Records</div>
          <div className="cms-kpi-value">{facets.counts?.active ?? 0}</div>
        </div>
        <div className="cms-kpi-card warn">
          <div className="cms-kpi-label">Archived Student Records</div>
          <div className="cms-kpi-value">{facets.counts?.archived ?? 0}</div>
        </div>
        <div className="cms-kpi-card">
          <div className="cms-kpi-label">Active / Soft-Deleted Excel Files</div>
          <div className="cms-kpi-value">{activeWorkbooks.length} / {deletedWorkbooks.length}</div>
        </div>
        <div className="cms-kpi-card danger">
          <div className="cms-kpi-label">Past Retention Period ({policy.retention_years ?? 5} yrs)</div>
          <div className="cms-kpi-value">{facets.counts?.retention_eligible ?? 0}</div>
        </div>
      </div>

      {/* Clear Section Tabs */}
      <div className="d-flex gap-1 flex-wrap mb-3">
        {(
          [
            ["active", "1. Active Datasets & Records"],
            ["archived", "2. Archived & Soft-Deleted"],
            ["policy", "3. Retention Periods & Rules"],
            ["restore", "4. Restore Records & Datasets"],
            ["permanent", "5. Permanent Deletion"],
            ["wipe", "6. Server Erase Switch & Backups"],
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={`btn btn-sm cms-btn ${sectionTab === key ? "cms-btn-primary" : "btn-outline-secondary"}`}
            onClick={() => {
              setSectionTab(key);
              setPage(1);
              setSelectedIds([]);
              setPreviewData(null);
              setErr("");
            }}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Section 3: Retention Periods & Rules */}
      {sectionTab === "policy" && (
        <div className="row g-3 mb-3">
          <div className="col-12 col-lg-6">
            <div className="cms-box h-100 mb-0">
              <div className="cms-box-header">
                <span>Retention Periods & Safety Protections</span>
              </div>
              <div className="cms-box-body">
                <p className="small text-muted">
                  Configure how long graduated student data must be kept and what safety checks protect active workflows and issued certificates.
                </p>
                <form onSubmit={savePolicy} className="row g-2">
                  <div className="col-12 col-sm-5">
                    <label className="form-label small fw-semibold mb-1">Keep Records After Graduation (Years)</label>
                    <input
                      type="number"
                      min={0}
                      max={50}
                      className="form-control form-control-sm"
                      value={policy.retention_years ?? 5}
                      onChange={(e) => setPolicy({ ...policy, retention_years: Number(e.target.value) })}
                    />
                  </div>
                  <div className="col-12 d-flex flex-column gap-2 small mt-2">
                    <label className="d-flex align-items-start gap-2">
                      <input
                        type="checkbox"
                        checked={!!policy.archive_before_delete}
                        onChange={(e) => setPolicy({ ...policy, archive_before_delete: e.target.checked })}
                      />
                      <span><strong>Require Archiving First:</strong> Records must be archived before permanent deletion is allowed.</span>
                    </label>
                    <label className="d-flex align-items-start gap-2">
                      <input
                        type="checkbox"
                        checked={!!policy.block_delete_with_pending_requests}
                        onChange={(e) => setPolicy({ ...policy, block_delete_with_pending_requests: e.target.checked })}
                      />
                      <span><strong>Protect Ongoing Applications:</strong> Never permanently remove students with pending/unissued certificate requests.</span>
                    </label>
                    <label className="d-flex align-items-start gap-2">
                      <input
                        type="checkbox"
                        checked={!!policy.block_delete_with_issued_certificates}
                        onChange={(e) => setPolicy({ ...policy, block_delete_with_issued_certificates: e.target.checked })}
                      />
                      <span><strong>Preserve Issued Certificates & Audit History:</strong> Keep historical student records whenever certificates were issued.</span>
                    </label>
                    <label className="d-flex align-items-start gap-2">
                      <input
                        type="checkbox"
                        checked={!!policy.auto_deactivate_archived_students}
                        onChange={(e) => setPolicy({ ...policy, auto_deactivate_archived_students: e.target.checked })}
                      />
                      <span><strong>Pause Login on Archive:</strong> Automatically prevent student portal sign-ins when a cohort is archived.</span>
                    </label>
                  </div>
                  <div className="col-12 mt-2">
                    <button type="submit" className="btn btn-sm cms-btn cms-btn-primary" disabled={busy}>
                      Save Retention Rules
                    </button>
                  </div>
                </form>
              </div>
            </div>
          </div>

          <div className="col-12 col-lg-6">
            <div className="cms-box h-100 mb-0">
              <div className="cms-box-header">
                <span>Institution Certificate Numbering Defaults</span>
              </div>
              <div className="cms-box-body">
                <form onSubmit={savePortalConfig} className="row g-2">
                  <div className="col-12 col-sm-6">
                    <label className="form-label small mb-1">Institution Name</label>
                    <input
                      className="form-control form-control-sm"
                      value={portalCfg.institution_name || ""}
                      onChange={(e) => setPortalCfg({ ...portalCfg, institution_name: e.target.value })}
                      required
                    />
                  </div>
                  <div className="col-6 col-sm-3">
                    <label className="form-label small mb-1">Certificate Prefix</label>
                    <input
                      className="form-control form-control-sm"
                      placeholder="e.g. UNIV"
                      value={portalCfg.institution_code || ""}
                      onChange={(e) => setPortalCfg({ ...portalCfg, institution_code: e.target.value })}
                    />
                  </div>
                  <div className="col-6 col-sm-3">
                    <label className="form-label small mb-1">Default Dept Code</label>
                    <input
                      className="form-control form-control-sm"
                      placeholder="e.g. GEN"
                      value={portalCfg.default_department_code || ""}
                      onChange={(e) => setPortalCfg({ ...portalCfg, default_department_code: e.target.value })}
                    />
                  </div>
                  <div className="col-12">
                    <label className="form-label small mb-1">Default Certificate Number Pattern</label>
                    <input
                      className="form-control form-control-sm"
                      value={portalCfg.default_numbering_pattern || ""}
                      onChange={(e) => setPortalCfg({ ...portalCfg, default_numbering_pattern: e.target.value })}
                    />
                  </div>
                  <div className="col-12 pt-2 border-top mt-2">
                    <div className="small fw-semibold">Institutional Privacy Notice &amp; DPDP Contact (Optional)</div>
                  </div>
                  <div className="col-12 col-sm-6">
                    <label className="form-label small mb-1">Data Protection / Grievance Officer</label>
                    <input
                      className="form-control form-control-sm"
                      placeholder="Officer name or title"
                      value={portalCfg.grievance_officer_name || ""}
                      onChange={(e) => setPortalCfg({ ...portalCfg, grievance_officer_name: e.target.value })}
                    />
                  </div>
                  <div className="col-12 col-sm-6">
                    <label className="form-label small mb-1">Officer Contact (Email / Helpline)</label>
                    <input
                      className="form-control form-control-sm"
                      placeholder="e.g. privacy@institution.edu"
                      value={portalCfg.grievance_officer_contact || ""}
                      onChange={(e) => setPortalCfg({ ...portalCfg, grievance_officer_contact: e.target.value })}
                    />
                  </div>
                  <div className="col-12 col-sm-6">
                    <label className="form-label small mb-1">Privacy Policy URL</label>
                    <input
                      className="form-control form-control-sm"
                      placeholder="https://... or /privacy"
                      value={portalCfg.privacy_notice_url || ""}
                      onChange={(e) => setPortalCfg({ ...portalCfg, privacy_notice_url: e.target.value })}
                    />
                  </div>
                  <div className="col-12 col-sm-6">
                    <label className="form-label small mb-1">Under-18 / Consent Applicability Note</label>
                    <input
                      className="form-control form-control-sm"
                      placeholder="Configured by institution legal policy"
                      value={portalCfg.minor_consent_note || ""}
                      onChange={(e) => setPortalCfg({ ...portalCfg, minor_consent_note: e.target.value })}
                    />
                  </div>
                  <div className="col-12">
                    <label className="form-label small mb-1">Privacy Notice Summary (Shown on Sign-In Only If Filled)</label>
                    <textarea
                      rows={2}
                      className="form-control form-control-sm"
                      placeholder="Institutional purpose & retention notice"
                      value={portalCfg.privacy_notice_text || ""}
                      onChange={(e) => setPortalCfg({ ...portalCfg, privacy_notice_text: e.target.value })}
                    />
                  </div>
                  <div className="col-12">
                    <button type="submit" className="btn btn-sm cms-btn cms-btn-primary" disabled={busy}>
                      Save Institution Settings
                    </button>
                  </div>
                </form>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Active Datasets Summary (Section 1) vs Soft-Deleted Datasets (Sections 2 & 4) */}
      {(sectionTab === "active" || sectionTab === "archived" || sectionTab === "restore") && (
        <div className="cms-box mb-3">
          <div className="cms-box-header">
            <span>
              {sectionTab === "active"
                ? `Active Uploaded Excel Datasets (${activeWorkbooks.length})`
                : `Soft-Deleted Excel Datasets — Recoverable (${deletedWorkbooks.length})`}
            </span>
          </div>
          <div className="cms-box-body p-2">
            {sectionTab === "active" ? (
              activeWorkbooks.length === 0 ? (
                <div className="small text-muted p-2">No active Excel datasets uploaded yet.</div>
              ) : (
                <div className="table-responsive">
                  <table className="table table-bordered table-sm mb-0 small">
                    <thead className="table-light">
                      <tr>
                        <th>Filename</th>
                        <th>Upload Date</th>
                        <th>Linked Student Records</th>
                        <th>Import Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {activeWorkbooks.map((w) => (
                        <tr key={w.id}>
                          <td><strong>{w.original_filename}</strong> ({w.selected_sheet})</td>
                          <td>{w.uploaded_at?.slice(0, 16).replace("T", " ")}</td>
                          <td>{w.record_count ?? w.valid_rows} ({w.active_record_count ?? w.valid_rows} active)</td>
                          <td><span className="cms-badge cms-badge-ok">{w.import_status_label || "Active"}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )
            ) : deletedWorkbooks.length === 0 ? (
              <div className="small text-muted p-2">No soft-deleted Excel datasets waiting for recovery.</div>
            ) : (
              <div className="table-responsive">
                <table className="table table-bordered table-sm mb-0 small">
                  <thead className="table-light">
                    <tr>
                      <th>Dataset Filename</th>
                      <th>Deleted On</th>
                      <th>Linked Records</th>
                      <th>Reason</th>
                      <th>Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {deletedWorkbooks.map((w) => (
                      <tr key={w.id}>
                        <td><strong>{w.original_filename}</strong></td>
                        <td>{w.deleted_at?.slice(0, 16).replace("T", " ") || "—"}</td>
                        <td>{w.record_count ?? w.valid_rows}</td>
                        <td>{w.delete_reason || "—"}</td>
                        <td>
                          <div className="d-flex gap-1">
                            <button
                              type="button"
                              className="btn btn-sm cms-btn cms-btn-success"
                              disabled={busy}
                              onClick={() => handleRestoreWorkbook(w)}
                            >
                              Restore Dataset
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm cms-btn cms-btn-danger"
                              disabled={busy}
                              onClick={() => {
                                setPurgeTargetWb(w);
                                setPurgePhraseInput("");
                                setErr("");
                              }}
                            >
                              Permanent Purge
                            </button>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {purgeTargetWb && (
              <div className="p-2 mt-2 border border-danger bg-light small">
                <div className="fw-semibold mb-1">
                  Permanent Purge of <code>{purgeTargetWb.original_filename}</code>: removes the encrypted file and unreferenced rows while preserving certificate history and audit logs. Type <code>PERMANENTLY DELETE</code> to proceed:
                </div>
                <div className="d-flex flex-wrap gap-2 align-items-center">
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    style={{ maxWidth: 240 }}
                    placeholder="Type PERMANENTLY DELETE"
                    value={purgePhraseInput}
                    onChange={(e) => setPurgePhraseInput(e.target.value)}
                  />
                  <button
                    type="button"
                    className="btn btn-sm cms-btn cms-btn-danger"
                    disabled={busy || purgePhraseInput.trim() !== "PERMANENTLY DELETE"}
                    onClick={() => handlePurgeWorkbook(purgeTargetWb)}
                  >
                    Confirm &amp; Verify Identity
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-secondary cms-btn"
                    onClick={() => {
                      setPurgeTargetWb(null);
                      setPurgePhraseInput("");
                    }}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Section 6: Server Erase Switch & Separate Backup Controls */}
      {sectionTab === "wipe" && (
        <>
          <div className="cms-box border-danger mb-3" data-testid="server-erase-switch-box">
            <div className="cms-box-header bg-danger text-white">
              <span>Server Data Erase Switch (Preserves Management, Faculty Powers &amp; Backups)</span>
            </div>
            <div className="cms-box-body bg-white">
              <div className="alert alert-warning rounded-0 small py-2 mb-3">
                <strong>Protected (Will NOT Be Erased):</strong> All Administrator and Faculty management accounts, passwords, TOTP MFA secrets, all Faculty permissions/powers, tamper-evident Audit Logs, and all saved encrypted <code>.ucbak</code> backup archives (which can be cleared separately below).<br />
                <strong>Will Be Erased:</strong> All uploaded Excel Workbooks, Student Master Records, Events, Certificate Types, Questions, PDF Templates, Certificate Requests, Uploaded Attachments, Issued Certificates, Background Jobs, Notifications, and custom fields.
              </div>

              <div className="form-check form-switch mb-2">
                <input
                  id="cms-erase-switch-toggle"
                  className="form-check-input"
                  type="checkbox"
                  role="switch"
                  checked={eraseSwitchArmed}
                  onChange={(e) => setEraseSwitchArmed(e.target.checked)}
                />
                <label className="form-check-label fw-semibold small" htmlFor="cms-erase-switch-toggle">
                  Erase Switch: {eraseSwitchArmed ? "ARMED (Ready to erase operational data while keeping management, faculty powers & backups)" : "OFF (Safe lock — turn switch ON to enable erase execution)"}
                </label>
              </div>

              <div className="mb-3">
                <label className="d-flex align-items-start gap-2 small">
                  <input
                    type="checkbox"
                    checked={wipeStudentAccounts}
                    onChange={(e) => {
                      setWipeStudentAccounts(e.target.checked);
                      setWipePreview(null);
                    }}
                  />
                  <span>
                    <strong>Also clear student portal profiles (Recommended):</strong> Removes synced student login rows created from wiped Master Data so new uploads start cleanly. Uncheck to retain student user rows.
                  </span>
                </label>
              </div>

              <button
                type="button"
                className="btn btn-sm cms-btn cms-btn-warning mb-3"
                disabled={busy}
                onClick={previewFullWipe}
              >
                {busy ? <CmsInlineSpinner label="Checking..." /> : "Preview Erase Impact"}
              </button>

              {wipePreview && (
                <div className="p-3 border bg-light">
                  <div className="fw-bold mb-2">Impact Summary</div>
                  <div className="d-flex flex-wrap gap-2 mb-2 small">
                    <span className="badge bg-danger">Workbooks: {wipePreview.impact?.master_workbooks ?? 0}</span>
                    <span className="badge bg-danger">Student Master Rows: {wipePreview.impact?.student_master_records ?? 0}</span>
                    <span className="badge bg-danger">Events: {wipePreview.impact?.events ?? 0}</span>
                    <span className="badge bg-danger">Cert Types: {wipePreview.impact?.certificate_types ?? 0}</span>
                    <span className="badge bg-danger">Questions: {wipePreview.impact?.questions ?? 0}</span>
                    <span className="badge bg-danger">Templates: {wipePreview.impact?.certificate_templates ?? 0}</span>
                    <span className="badge bg-danger">Requests: {wipePreview.impact?.certificate_requests ?? 0}</span>
                    <span className="badge bg-danger">Issued Certs: {wipePreview.impact?.issued_certificates ?? 0}</span>
                    <span className="badge bg-danger">Student Profiles: {wipePreview.impact?.student_accounts ?? 0}</span>
                  </div>
                  <div className="d-flex flex-wrap gap-2 mb-3 small">
                    <span className="badge bg-success">Preserved Admins: {wipePreview.preserved?.admin_users ?? 0}</span>
                    <span className="badge bg-success">Preserved Faculty: {wipePreview.preserved?.faculty_users ?? 0}</span>
                    <span className="badge bg-success">Preserved Faculty Powers: {wipePreview.preserved?.faculty_permissions ?? 0}</span>
                    <span className="badge bg-info text-dark">Preserved Backups: {wipePreview.preserved?.backup_archives ?? 0}</span>
                    <span className="badge bg-secondary">Preserved Audit Logs: {wipePreview.preserved?.audit_logs ?? 0}</span>
                  </div>

                  <div className="row g-2 align-items-end">
                    <div className="col-12 col-md-5">
                      <label className="form-label small fw-semibold mb-1">Audit Trail Reason</label>
                      <input
                        type="text"
                        className="form-control form-control-sm"
                        placeholder="e.g. Reset server data while keeping management & backups"
                        value={wipeReason}
                        onChange={(e) => setWipeReason(e.target.value)}
                      />
                    </div>
                    <div className="col-12 col-md-4">
                      <label className="form-label small fw-semibold text-danger mb-1">Type <code>WIPE ALL DATA</code></label>
                      <input
                        type="text"
                        className="form-control form-control-sm"
                        placeholder="WIPE ALL DATA"
                        value={wipeConfirmPhrase}
                        onChange={(e) => setWipeConfirmPhrase(e.target.value)}
                      />
                    </div>
                    <div className="col-12 col-md-3">
                      <button
                        type="button"
                        className="btn btn-sm cms-btn cms-btn-danger w-100"
                        disabled={busy || !eraseSwitchArmed}
                        onClick={executeFullWipe}
                      >
                        {busy ? <CmsInlineSpinner label="Erasing..." /> : "Execute Server Erase"}
                      </button>
                    </div>
                  </div>

                  {(wipeReauthRequired || wipePassword || wipeTotpCode) && (
                    <div className="mt-3 p-2 border border-warning bg-white">
                      <div className="small fw-semibold text-danger mb-2">
                        Elevated Administrator Verification Required
                      </div>
                      <div className="row g-2">
                        <div className="col-12 col-md-6">
                          <label className="form-label small mb-1" htmlFor="cms-wipe-reauth-pw">Current Password</label>
                          <input
                            id="cms-wipe-reauth-pw"
                            type="password"
                            className="form-control form-control-sm"
                            placeholder="Enter administrator password"
                            value={wipePassword}
                            onChange={(e) => setWipePassword(e.target.value)}
                            autoComplete="current-password"
                          />
                        </div>
                        {mfaEnabled && (
                          <div className="col-12 col-md-6">
                            <label className="form-label small mb-1" htmlFor="cms-wipe-reauth-totp">Authenticator / Backup Code</label>
                            <input
                              id="cms-wipe-reauth-totp"
                              type="text"
                              className="form-control form-control-sm"
                              placeholder="6-digit TOTP or backup code"
                              value={wipeTotpCode}
                              onChange={(e) => setWipeTotpCode(e.target.value)}
                              autoComplete="one-time-code"
                            />
                          </div>
                        )}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          <ServerBackupManager mfaEnabled={mfaEnabled} onMessage={setMsg} onError={setErr} />
        </>
      )}

      {/* Student Cohort Filter & Action Area (Sections 1, 2, 4, 5) */}
      {sectionTab !== "policy" && sectionTab !== "wipe" && (
        <div className="cms-box">
          <div className="cms-box-header">
            <span>
              {sectionTab === "active" && `Active Student Records (${total})`}
              {sectionTab === "archived" && `Archived Student Records (${total})`}
              {sectionTab === "restore" && `Restore Archived Student Records (${total})`}
              {sectionTab === "permanent" && `Permanent Deletion of Eligible Student Records (${total} Archived)`}
            </span>
            <small className="fw-normal opacity-75">
              {sectionTab === "permanent"
                ? "Audit history and issued certificates always remain protected"
                : "Original Excel files remain intact unless explicitly purged"}
            </small>
          </div>
          <div className="cms-box-body">
            {sectionTab === "permanent" && (
              <div className="alert alert-warning rounded-0 small mb-3">
                <div className="fw-bold mb-1">Before Confirming Permanent Deletion:</div>
                <div>• <strong>What WILL be deleted:</strong> Only selected archived student master records that are past the {policy.retention_years ?? 5}-year retention window and have zero linked requests or certificates.</div>
                <div>• <strong>What WILL remain safe:</strong> All audit logs, all issued certificates, pending/historical certificate requests, and all unrelated student batches.</div>
              </div>
            )}

            <div className="row g-2 mb-3">
              <div className="col-6 col-md-2">
                <label className="form-label small mb-1">Batch</label>
                <select className="form-select form-select-sm" value={batchFilter} onChange={(e) => { setPage(1); setBatchFilter(e.target.value); }}>
                  <option value="">All Batches</option>
                  {(facets.batches || []).map((b: string) => <option key={b} value={b}>{b}</option>)}
                </select>
              </div>
              <div className="col-6 col-md-2">
                <label className="form-label small mb-1">Graduation Year</label>
                <select className="form-select form-select-sm" value={gradYearFilter} onChange={(e) => { setPage(1); setGradYearFilter(e.target.value); }}>
                  <option value="">All Years</option>
                  {(facets.graduation_years || []).map((yr: number) => <option key={yr} value={String(yr)}>{yr}</option>)}
                </select>
              </div>
              <div className="col-6 col-md-2">
                <label className="form-label small mb-1">Department</label>
                <select className="form-select form-select-sm" value={deptFilter} onChange={(e) => { setPage(1); setDeptFilter(e.target.value); }}>
                  <option value="">All Departments</option>
                  {(facets.departments || []).map((d: string) => <option key={d} value={d}>{d}</option>)}
                </select>
              </div>
              <div className="col-6 col-md-3">
                <label className="form-label small mb-1">Search Name or Reg No</label>
                <input
                  type="text"
                  className="form-control form-control-sm"
                  placeholder="Search..."
                  value={searchQ}
                  onChange={(e) => { setPage(1); setSearchQ(e.target.value); }}
                />
              </div>
              <div className="col-12 col-md-3">
                <label className="form-label small mb-1">Specific Register Nos (comma-separated)</label>
                <input
                  type="text"
                  className="form-control form-control-sm"
                  placeholder="e.g. REG101, REG102"
                  value={regNosInput}
                  onChange={(e) => { setPage(1); setRegNosInput(e.target.value); }}
                />
              </div>
            </div>

            {loading ? (
              <CmsSkeletonTable rows={5} cols={6} />
            ) : (
              <div className="table-responsive">
                <table className="table table-bordered table-sm mb-2">
                  <thead className="table-light">
                    <tr>
                      <th style={{ width: 34 }}>
                        <input
                          type="checkbox"
                          checked={records.length > 0 && records.every((r) => selectedIds.includes(r.id))}
                          onChange={(e) => setSelectedIds(e.target.checked ? records.map((r) => r.id) : [])}
                        />
                      </th>
                      <th>Register No</th>
                      <th>Student Name</th>
                      <th>Department</th>
                      <th>Batch / Graduation</th>
                      <th>Dependencies & Protection</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    {records.length === 0 ? (
                      <tr>
                        <td colSpan={7} className="text-center text-muted py-3">
                          No records in this lifecycle stage match your filters.
                        </td>
                      </tr>
                    ) : (
                      records.map((r) => {
                        const d = r.dependencies || {};
                        return (
                          <tr key={r.id}>
                            <td>
                              <input
                                type="checkbox"
                                checked={selectedIds.includes(r.id)}
                                onChange={(e) =>
                                  setSelectedIds((prev) =>
                                    e.target.checked ? [...prev, r.id] : prev.filter((x) => x !== r.id)
                                  )
                                }
                              />
                            </td>
                            <td><code>{r.registration_number}</code></td>
                            <td>
                              <div className="fw-semibold">{r.full_name}</div>
                              {r.email && <div className="small text-muted">{r.email}</div>}
                            </td>
                            <td>{r.department || "—"}</td>
                            <td>
                              {r.batch_label || "—"}
                              {r.graduation_year ? ` (Class of ${r.graduation_year})` : ""}
                            </td>
                            <td className="small">
                              Pending Req: <strong>{d.pending_requests ?? 0}</strong> · Issued Certs: <strong>{d.issued_certificates ?? 0}</strong>
                              {d.retention_unlock_year ? <div className="text-muted">Protected until {d.retention_unlock_year}</div> : null}
                            </td>
                            <td>
                              {r.is_archived ? (
                                <span className="cms-badge cms-badge-warn">Archived</span>
                              ) : (
                                <span className="cms-badge cms-badge-ok">Active</span>
                              )}
                            </td>
                          </tr>
                        );
                      })
                    )}
                  </tbody>
                </table>
              </div>
            )}

            {total > 0 && (
              <PaginationControls
                className="mb-3"
                currentPage={page}
                totalItems={total}
                pageSize={20}
                disabled={loading}
                onPageChange={setPage}
              />
            )}

            {/* Guided Dry-Run Action Bar */}
            <div className="border p-3 bg-light">
              <div className="row g-2 align-items-end">
                <div className="col-12 col-md-7">
                  <label className="form-label small fw-semibold mb-1">Audit Trail Reason</label>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    placeholder="Explain why these student records are being archived, restored, or purged"
                    value={reason}
                    onChange={(e) => setReason(e.target.value)}
                  />
                </div>
                <div className="col-12 col-md-5 d-flex gap-2">
                  {sectionTab === "active" && (
                    <button
                      type="button"
                      className="btn btn-sm cms-btn btn-warning flex-grow-1"
                      disabled={busy}
                      onClick={() => runPreview("archive")}
                    >
                      {busy ? <CmsInlineSpinner label="Checking..." /> : "Check Impact & Archive Selected Cohort"}
                    </button>
                  )}
                  {(sectionTab === "archived" || sectionTab === "restore") && (
                    <button
                      type="button"
                      className="btn btn-sm cms-btn cms-btn-success flex-grow-1"
                      disabled={busy}
                      onClick={() => runPreview("restore")}
                    >
                      {busy ? <CmsInlineSpinner label="Checking..." /> : "Check Impact & Restore Records"}
                    </button>
                  )}
                  {sectionTab === "permanent" && (
                    <button
                      type="button"
                      className="btn btn-sm cms-btn cms-btn-danger flex-grow-1"
                      disabled={busy}
                      onClick={() => runPreview("permanent_delete")}
                    >
                      {busy ? <CmsInlineSpinner label="Checking..." /> : "Check Impact Before Permanent Deletion"}
                    </button>
                  )}
                </div>
              </div>

              {previewData && (
                <div className="mt-3 p-3 bg-white border">
                  <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
                    <strong>Impact Preview ({previewOp.replace("_", " ").toUpperCase()})</strong>
                    <span className="cms-badge cms-badge-ok">Original Excel Workbooks Untouched</span>
                  </div>
                  <div className="d-flex flex-wrap gap-2 mb-2 small">
                    <span className="badge bg-secondary">Matched: {previewData.summary?.matched_count ?? 0}</span>
                    <span className="badge bg-success">Eligible to Process: {previewData.summary?.eligible_count ?? 0}</span>
                    <span className="badge bg-warning text-dark">Protected / Skipped: {previewData.summary?.blocked_count ?? 0}</span>
                  </div>

                  {(previewData.blocked_records || []).length > 0 && (
                    <div className="mb-2 small text-danger">
                      Protected automatically (will NOT be touched):{" "}
                      {previewData.blocked_records.slice(0, 6).map((b: any) => `${b.registration_number} (${(b.block_reasons || []).join(", ")})`).join(" · ")}
                    </div>
                  )}

                  {(previewData.eligible_records || []).length > 0 && (
                    <div className="row g-2 mt-2 align-items-end">
                      <div className="col-6 col-md-3">
                        <label className="form-label small mb-1">Confirm count ({previewData.summary?.eligible_count})</label>
                        <input
                          type="number"
                          className="form-control form-control-sm"
                          value={confirmCountInput}
                          onChange={(e) => setConfirmCountInput(e.target.value)}
                          placeholder={String(previewData.summary?.eligible_count ?? 0)}
                        />
                      </div>
                      {previewOp === "permanent_delete" && (
                        <div className="col-12 col-md-5">
                          <label className="form-label small mb-1 text-danger">Type <code>PERMANENTLY DELETE</code></label>
                          <input
                            type="text"
                            className="form-control form-control-sm"
                            value={confirmPhrase}
                            onChange={(e) => setConfirmPhrase(e.target.value)}
                            placeholder="PERMANENTLY DELETE"
                          />
                        </div>
                      )}
                      <div className="col-12 col-md-4">
                        <button
                          type="button"
                          className={`btn btn-sm cms-btn w-100 ${previewOp === "permanent_delete" ? "cms-btn-danger" : "cms-btn-success"}`}
                          disabled={busy}
                          onClick={executeLifecycle}
                        >
                          {previewOp === "permanent_delete"
                            ? "Confirm Permanent Deletion"
                            : previewOp === "restore"
                            ? "Confirm Restore"
                            : "Confirm Archive"}
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
};
