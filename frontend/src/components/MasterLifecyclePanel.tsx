import React, { useCallback, useEffect, useState } from "react";
import { apiRequest, promptAndReauthenticate } from "../api/client";
import { UcertInlineSpinner, UcertSkeletonTable } from "./UcertLoader";

type RetentionSectionTab = "active" | "archived" | "policy" | "restore" | "permanent";

export const MasterLifecyclePanel: React.FC<{ onPortalConfigUpdated?: () => void }> = ({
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
    institution_name: "University Certificate Portal",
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
    const phrase = window.prompt(
      `Permanent Purge: Removing '${wb.original_filename}' deletes its encrypted source file and unreferenced rows.\nExisting issued certificates, requests, and audit logs will REMAIN safe.\nType PERMANENTLY DELETE to continue:`
    );
    if (phrase !== "PERMANENTLY DELETE") return;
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

  return (
    <>
      {err && <div className="alert alert-danger rounded-0 py-2">{err}</div>}
      {msg && <div className="alert alert-success rounded-0 py-2">{msg}</div>}

      {/* Summary KPIs */}
      <div className="ucert-kpi-grid mb-3">
        <div className="ucert-kpi-card ok">
          <div className="ucert-kpi-label">Active Student Records</div>
          <div className="ucert-kpi-value">{facets.counts?.active ?? 0}</div>
        </div>
        <div className="ucert-kpi-card warn">
          <div className="ucert-kpi-label">Archived Student Records</div>
          <div className="ucert-kpi-value">{facets.counts?.archived ?? 0}</div>
        </div>
        <div className="ucert-kpi-card">
          <div className="ucert-kpi-label">Active / Soft-Deleted Excel Files</div>
          <div className="ucert-kpi-value">{activeWorkbooks.length} / {deletedWorkbooks.length}</div>
        </div>
        <div className="ucert-kpi-card danger">
          <div className="ucert-kpi-label">Past Retention Period ({policy.retention_years ?? 5} yrs)</div>
          <div className="ucert-kpi-value">{facets.counts?.retention_eligible ?? 0}</div>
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
          ] as const
        ).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={`btn btn-sm ucert-btn ${sectionTab === key ? "ucert-btn-primary" : "btn-outline-secondary"}`}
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
            <div className="ucert-box h-100 mb-0">
              <div className="ucert-box-header">
                <span>Retention Periods & Safety Protections</span>
              </div>
              <div className="ucert-box-body">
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
                    <button type="submit" className="btn btn-sm ucert-btn ucert-btn-primary" disabled={busy}>
                      Save Retention Rules
                    </button>
                  </div>
                </form>
              </div>
            </div>
          </div>

          <div className="col-12 col-lg-6">
            <div className="ucert-box h-100 mb-0">
              <div className="ucert-box-header">
                <span>Institution Certificate Numbering Defaults</span>
              </div>
              <div className="ucert-box-body">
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
                  <div className="col-12">
                    <button type="submit" className="btn btn-sm ucert-btn ucert-btn-primary" disabled={busy}>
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
        <div className="ucert-box mb-3">
          <div className="ucert-box-header">
            <span>
              {sectionTab === "active"
                ? `Active Uploaded Excel Datasets (${activeWorkbooks.length})`
                : `Soft-Deleted Excel Datasets — Recoverable (${deletedWorkbooks.length})`}
            </span>
          </div>
          <div className="ucert-box-body p-2">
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
                          <td><span className="ucert-badge ucert-badge-ok">{w.import_status_label || "Active"}</span></td>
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
                              className="btn btn-sm ucert-btn ucert-btn-success"
                              disabled={busy}
                              onClick={() => handleRestoreWorkbook(w)}
                            >
                              Restore Dataset
                            </button>
                            <button
                              type="button"
                              className="btn btn-sm ucert-btn ucert-btn-danger"
                              disabled={busy}
                              onClick={() => handlePurgeWorkbook(w)}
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
          </div>
        </div>
      )}

      {/* Student Cohort Filter & Action Area (Sections 1, 2, 4, 5) */}
      {sectionTab !== "policy" && (
        <div className="ucert-box">
          <div className="ucert-box-header">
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
          <div className="ucert-box-body">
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
              <UcertSkeletonTable rows={5} cols={6} />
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
                                <span className="ucert-badge ucert-badge-warn">Archived</span>
                              ) : (
                                <span className="ucert-badge ucert-badge-ok">Active</span>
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

            {total > 20 && (
              <div className="d-flex justify-content-between align-items-center small mb-3">
                <span>Page {page} of {Math.ceil(total / 20)}</span>
                <div className="d-flex gap-1">
                  <button type="button" className="btn btn-sm btn-outline-secondary" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</button>
                  <button type="button" className="btn btn-sm btn-outline-secondary" disabled={page * 20 >= total} onClick={() => setPage((p) => p + 1)}>Next</button>
                </div>
              </div>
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
                      className="btn btn-sm ucert-btn btn-warning flex-grow-1"
                      disabled={busy}
                      onClick={() => runPreview("archive")}
                    >
                      {busy ? <UcertInlineSpinner label="Checking..." /> : "Check Impact & Archive Selected Cohort"}
                    </button>
                  )}
                  {(sectionTab === "archived" || sectionTab === "restore") && (
                    <button
                      type="button"
                      className="btn btn-sm ucert-btn ucert-btn-success flex-grow-1"
                      disabled={busy}
                      onClick={() => runPreview("restore")}
                    >
                      {busy ? <UcertInlineSpinner label="Checking..." /> : "Check Impact & Restore Records"}
                    </button>
                  )}
                  {sectionTab === "permanent" && (
                    <button
                      type="button"
                      className="btn btn-sm ucert-btn ucert-btn-danger flex-grow-1"
                      disabled={busy}
                      onClick={() => runPreview("permanent_delete")}
                    >
                      {busy ? <UcertInlineSpinner label="Checking..." /> : "Check Impact Before Permanent Deletion"}
                    </button>
                  )}
                </div>
              </div>

              {previewData && (
                <div className="mt-3 p-3 bg-white border">
                  <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
                    <strong>Impact Preview ({previewOp.replace("_", " ").toUpperCase()})</strong>
                    <span className="ucert-badge ucert-badge-ok">Original Excel Workbooks Untouched</span>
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
                          className={`btn btn-sm ucert-btn w-100 ${previewOp === "permanent_delete" ? "ucert-btn-danger" : "ucert-btn-success"}`}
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
