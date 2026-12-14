import React, { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { UcertInlineSpinner, UcertSkeletonTable } from "./UcertLoader";

export const MasterLifecyclePanel: React.FC<{ onPortalConfigUpdated?: () => void }> = ({
  onPortalConfigUpdated,
}) => {
  const [records, setRecords] = useState<any[]>([]);
  const [facets, setFacets] = useState<any>({ batches: [], graduation_years: [], departments: [], counts: {} });
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);

  // Filters
  const [batchFilter, setBatchFilter] = useState("");
  const [gradYearFilter, setGradYearFilter] = useState("");
  const [deptFilter, setDeptFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("all");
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

  // Lifecycle preview & confirmation
  const [operation, setOperation] = useState<"archive" | "restore" | "permanent_delete">("archive");
  const [reason, setReason] = useState("");
  const [previewData, setPreviewData] = useState<any>(null);
  const [confirmCountInput, setConfirmCountInput] = useState("");
  const [confirmPhrase, setConfirmPhrase] = useState("");

  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const loadData = useCallback(async () => {
    setLoading(true);
    setErr("");
    try {
      const qs = new URLSearchParams();
      qs.set("page", String(page));
      qs.set("page_size", "20");
      qs.set("status", statusFilter);
      if (batchFilter) qs.set("batch", batchFilter);
      if (gradYearFilter) qs.set("graduation_year", gradYearFilter);
      if (deptFilter) qs.set("department", deptFilter);
      if (searchQ.trim()) qs.set("q", searchQ.trim());
      if (regNosInput.trim()) qs.set("reg_nos", regNosInput.trim());

      const [recRes, polRes, cfgRes] = await Promise.all([
        apiRequest<any>(`/api/admin/master-records/?${qs.toString()}`),
        apiRequest<any>("/api/admin/retention-policy/"),
        apiRequest<any>("/api/admin/portal-config/"),
      ]);
      setRecords(recRes.results || []);
      setTotal(recRes.total || 0);
      setFacets(recRes.facets || { batches: [], graduation_years: [], departments: [], counts: {} });
      setPolicy(polRes);
      setPortalCfg(cfgRes);
    } catch (e: any) {
      setErr(e?.message || "Failed to load master records and retention settings.");
    } finally {
      setLoading(false);
    }
  }, [page, statusFilter, batchFilter, gradYearFilter, deptFilter, searchQ, regNosInput]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const buildFiltersPayload = () => {
    const regs = regNosInput
      .split(/[\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean);
    return {
      status: statusFilter,
      batch: batchFilter,
      graduation_year: gradYearFilter || null,
      department: deptFilter,
      q: searchQ.trim(),
      registration_numbers: regs,
      student_ids: selectedIds,
    };
  };

  const runPreview = async () => {
    setErr("");
    setMsg("");
    setPreviewData(null);
    setConfirmCountInput("");
    setConfirmPhrase("");
    const filters = buildFiltersPayload();
    if (
      !filters.batch &&
      !filters.graduation_year &&
      !filters.department &&
      !filters.q &&
      filters.registration_numbers.length === 0 &&
      filters.student_ids.length === 0
    ) {
      setErr("Select at least one filter, graduation batch/year, department, search, or individual student before running preview.");
      return;
    }
    setBusy(true);
    try {
      const res = await apiRequest<any>("/api/admin/master-records/lifecycle/", {
        method: "POST",
        body: JSON.stringify({
          operation,
          dry_run: true,
          filters,
        }),
      });
      setPreviewData(res);
    } catch (e: any) {
      setErr(e?.message || "Dry-run preview failed.");
    } finally {
      setBusy(false);
    }
  };

  const executeLifecycle = async () => {
    if (!previewData) return;
    setErr("");
    setMsg("");
    if (!reason.trim()) {
      setErr("Enter an institutional reason for the audit log.");
      return;
    }
    const expCount = Number(confirmCountInput);
    if (Number.isNaN(expCount) || expCount !== previewData.summary?.eligible_count) {
      setErr(`Confirmation mismatch: type ${previewData.summary?.eligible_count} to confirm affected eligible records.`);
      return;
    }
    if (operation === "permanent_delete") {
      if (confirmPhrase !== "PERMANENTLY DELETE") {
        setErr("Type exact phrase 'PERMANENTLY DELETE' before confirming permanent deletion.");
        return;
      }
      const pw = window.prompt("Elevated confirmation required. Enter Administrator password:");
      if (!pw) return;
      try {
        await apiRequest("/api/auth/reauthenticate/", {
          method: "POST",
          body: JSON.stringify({ password: pw }),
        });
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
          operation,
          dry_run: false,
          filters: buildFiltersPayload(),
          reason: reason.trim(),
          expected_eligible_count: expCount,
          confirm_phrase: confirmPhrase,
        }),
      });
      setMsg(
        `Operation '${res.operation}' completed: ${res.affected_count} record(s) processed, ${res.skipped_count} blocked/skipped. Source Master Workbooks remain untouched (Audit ID: ${res.audit_log_id}).`
      );
      setPreviewData(null);
      setSelectedIds([]);
      setReason("");
      setConfirmCountInput("");
      setConfirmPhrase("");
      await loadData();
    } catch (e: any) {
      setErr(e?.message || "Lifecycle execution failed.");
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
      setMsg("Institutional Master Data Retention Policy updated.");
      await loadData();
    } catch (ex: any) {
      setErr(ex?.message || "Failed to update retention policy.");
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
      setMsg("Institutional branding and certificate numbering configuration saved.");
      onPortalConfigUpdated?.();
      await loadData();
    } catch (ex: any) {
      setErr(ex?.message || "Failed to save portal configuration.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {err && <div className="alert alert-danger rounded-0 py-2">{err}</div>}
      {msg && <div className="alert alert-success rounded-0 py-2">{msg}</div>}

      {/* 1. Summary KPIs derived live from DB */}
      <div className="ucert-kpi-grid mb-3">
        <div className="ucert-kpi-card">
          <div className="ucert-kpi-label">Total Master Records</div>
          <div className="ucert-kpi-value">{facets.counts?.total ?? 0}</div>
        </div>
        <div className="ucert-kpi-card ok">
          <div className="ucert-kpi-label">Active Student Records</div>
          <div className="ucert-kpi-value">{facets.counts?.active ?? 0}</div>
        </div>
        <div className="ucert-kpi-card warn">
          <div className="ucert-kpi-label">Archived Records</div>
          <div className="ucert-kpi-value">{facets.counts?.archived ?? 0}</div>
        </div>
        <div className="ucert-kpi-card danger">
          <div className="ucert-kpi-label">Past Retention Window</div>
          <div className="ucert-kpi-value">{facets.counts?.retention_eligible ?? 0}</div>
        </div>
      </div>

      {/* 2. Institutional Defaults + Retention Policy */}
      <div className="row g-3 mb-3">
        <div className="col-12 col-lg-6">
          <div className="ucert-box h-100 mb-0">
            <div className="ucert-box-header">
              <span>Institutional Configuration (No Hardcoded Prefix)</span>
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
                  <label className="form-label small mb-1">Cert Prefix Code</label>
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
                  <label className="form-label small mb-1">Default Numbering Pattern</label>
                  <input
                    className="form-control form-control-sm"
                    value={portalCfg.default_numbering_pattern || ""}
                    onChange={(e) => setPortalCfg({ ...portalCfg, default_numbering_pattern: e.target.value })}
                  />
                </div>
                <div className="col-12">
                  <button type="submit" className="btn btn-sm ucert-btn ucert-btn-primary" disabled={busy}>
                    Save Institutional Defaults
                  </button>
                </div>
              </form>
            </div>
          </div>
        </div>

        <div className="col-12 col-lg-6">
          <div className="ucert-box h-100 mb-0">
            <div className="ucert-box-header">
              <span>Master Data Retention & Archival Policy</span>
            </div>
            <div className="ucert-box-body">
              <form onSubmit={savePolicy} className="row g-2">
                <div className="col-12 col-sm-4">
                  <label className="form-label small mb-1">Retention Period (Years)</label>
                  <input
                    type="number"
                    min={0}
                    max={50}
                    className="form-control form-control-sm"
                    value={policy.retention_years ?? 5}
                    onChange={(e) => setPolicy({ ...policy, retention_years: Number(e.target.value) })}
                  />
                </div>
                <div className="col-12 col-sm-8 d-flex flex-column gap-1 small pt-1">
                  <label className="d-flex align-items-center gap-2">
                    <input
                      type="checkbox"
                      checked={!!policy.archive_before_delete}
                      onChange={(e) => setPolicy({ ...policy, archive_before_delete: e.target.checked })}
                    />
                    Require Archive before Permanent Deletion
                  </label>
                  <label className="d-flex align-items-center gap-2">
                    <input
                      type="checkbox"
                      checked={!!policy.block_delete_with_pending_requests}
                      onChange={(e) => setPolicy({ ...policy, block_delete_with_pending_requests: e.target.checked })}
                    />
                    Block Deletion if Pending Requests Exist
                  </label>
                  <label className="d-flex align-items-center gap-2">
                    <input
                      type="checkbox"
                      checked={!!policy.block_delete_with_issued_certificates}
                      onChange={(e) => setPolicy({ ...policy, block_delete_with_issued_certificates: e.target.checked })}
                    />
                    Protect Issued Certificates & Audit History from Deletion
                  </label>
                  <label className="d-flex align-items-center gap-2">
                    <input
                      type="checkbox"
                      checked={!!policy.auto_deactivate_archived_students}
                      onChange={(e) => setPolicy({ ...policy, auto_deactivate_archived_students: e.target.checked })}
                    />
                    Disable Active Portal Login When Student Record Archived
                  </label>
                </div>
                <div className="col-12">
                  <button type="submit" className="btn btn-sm ucert-btn ucert-btn-primary" disabled={busy}>
                    Save Retention Policy
                  </button>
                </div>
              </form>
            </div>
          </div>
        </div>
      </div>

      {/* 3. Cohort / Student Filter & Browser */}
      <div className="ucert-box">
        <div className="ucert-box-header">
          <span>Master Student Records ({total} matching)</span>
          <small className="fw-normal opacity-75">Original uploaded Master Excel files remain untouched</small>
        </div>
        <div className="ucert-box-body">
          <div className="row g-2 mb-3">
            <div className="col-6 col-md-2">
              <label className="form-label small mb-1">Batch</label>
              <select
                className="form-select form-select-sm"
                value={batchFilter}
                onChange={(e) => {
                  setPage(1);
                  setBatchFilter(e.target.value);
                }}
              >
                <option value="">All Batches</option>
                {(facets.batches || []).map((b: string) => (
                  <option key={b} value={b}>{b}</option>
                ))}
              </select>
            </div>
            <div className="col-6 col-md-2">
              <label className="form-label small mb-1">Graduation Year</label>
              <select
                className="form-select form-select-sm"
                value={gradYearFilter}
                onChange={(e) => {
                  setPage(1);
                  setGradYearFilter(e.target.value);
                }}
              >
                <option value="">All Years</option>
                {(facets.graduation_years || []).map((yr: number) => (
                  <option key={yr} value={String(yr)}>{yr}</option>
                ))}
              </select>
            </div>
            <div className="col-6 col-md-2">
              <label className="form-label small mb-1">Department</label>
              <select
                className="form-select form-select-sm"
                value={deptFilter}
                onChange={(e) => {
                  setPage(1);
                  setDeptFilter(e.target.value);
                }}
              >
                <option value="">All Departments</option>
                {(facets.departments || []).map((d: string) => (
                  <option key={d} value={d}>{d}</option>
                ))}
              </select>
            </div>
            <div className="col-6 col-md-2">
              <label className="form-label small mb-1">Lifecycle State</label>
              <select
                className="form-select form-select-sm"
                value={statusFilter}
                onChange={(e) => {
                  setPage(1);
                  setStatusFilter(e.target.value);
                }}
              >
                <option value="all">All Records</option>
                <option value="active">Active Only</option>
                <option value="archived">Archived Only</option>
              </select>
            </div>
            <div className="col-12 col-md-4">
              <label className="form-label small mb-1">Search Name / Reg No / Email</label>
              <input
                type="text"
                className="form-control form-control-sm"
                placeholder="Search student or register number..."
                value={searchQ}
                onChange={(e) => {
                  setPage(1);
                  setSearchQ(e.target.value);
                }}
              />
            </div>
            <div className="col-12">
              <label className="form-label small mb-1">Specific Register Numbers (optional comma-separated target list)</label>
              <input
                type="text"
                className="form-control form-control-sm"
                placeholder="Enter exact register numbers separated by commas..."
                value={regNosInput}
                onChange={(e) => {
                  setPage(1);
                  setRegNosInput(e.target.value);
                }}
              />
            </div>
          </div>

          {loading ? (
            <UcertSkeletonTable rows={6} cols={6} />
          ) : (
            <div className="table-responsive">
              <table className="table table-bordered table-sm mb-2">
                <thead>
                  <tr>
                    <th style={{ width: 34 }}>
                      <input
                        type="checkbox"
                        checked={records.length > 0 && records.every((r) => selectedIds.includes(r.id))}
                        onChange={(e) =>
                          setSelectedIds(e.target.checked ? records.map((r) => r.id) : [])
                        }
                      />
                    </th>
                    <th>Register No</th>
                    <th>Student Name</th>
                    <th>Department</th>
                    <th>Batch / Grad Year</th>
                    <th>Dependencies & Retention</th>
                    <th>State</th>
                  </tr>
                </thead>
                <tbody>
                  {records.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="text-center text-muted py-3">
                        No Master Data student records match the current filters.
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
                            Pending Req: <strong>{d.pending_requests ?? 0}</strong> · Issued:{" "}
                            <strong>{d.issued_certificates ?? 0}</strong>
                            {d.retention_unlock_year ? (
                              <div className="text-muted">Retain until {d.retention_unlock_year}</div>
                            ) : null}
                          </td>
                          <td>
                            {r.is_archived ? (
                              <div>
                                <span className="ucert-badge ucert-badge-warn">Archived</span>
                                {r.archive_reason && (
                                  <div className="small text-muted mt-1">{r.archive_reason}</div>
                                )}
                              </div>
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
                <button
                  type="button"
                  className="btn btn-sm btn-outline-secondary"
                  disabled={page <= 1}
                  onClick={() => setPage((p) => p - 1)}
                >
                  Previous
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-outline-secondary"
                  disabled={page * 20 >= total}
                  onClick={() => setPage((p) => p + 1)}
                >
                  Next
                </button>
              </div>
            </div>
          )}

          {/* 4. Lifecycle Action & Dry-Run Execution Box */}
          <div className="border rounded p-3 bg-light">
            <h6 className="fw-bold mb-2">Batch / Cohort Lifecycle Action (Dry-Run First)</h6>
            <div className="row g-2 align-items-end">
              <div className="col-12 col-md-4">
                <label className="form-label small mb-1">Lifecycle Operation</label>
                <select
                  className="form-select form-select-sm"
                  value={operation}
                  onChange={(e) => {
                    setOperation(e.target.value as any);
                    setPreviewData(null);
                  }}
                >
                  <option value="archive">Archive Cohort (Preserve Historical Audit & Certs)</option>
                  <option value="restore">Restore Archived Cohort to Active Status</option>
                  <option value="permanent_delete">Permanent Deletion (Only Past Retention & Unreferenced)</option>
                </select>
              </div>
              <div className="col-12 col-md-5">
                <label className="form-label small mb-1">Audit Trail Reason</label>
                <input
                  type="text"
                  className="form-control form-control-sm"
                  placeholder="e.g. Graduating cohort post-convocation archival"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </div>
              <div className="col-12 col-md-3">
                <button
                  type="button"
                  className="btn btn-sm ucert-btn ucert-btn-primary w-100"
                  disabled={busy}
                  onClick={runPreview}
                >
                  {busy ? <UcertInlineSpinner label="Checking..." /> : "Preview Affected Records (Dry Run)"}
                </button>
              </div>
            </div>

            {previewData && (
              <div className="mt-3 p-3 bg-white border rounded">
                <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
                  <strong>
                    Dry-Run Impact Summary ({previewData.operation.toUpperCase()})
                  </strong>
                  <span className="ucert-badge ucert-badge-ok">
                    Original Excel Workbooks Untouched
                  </span>
                </div>
                <div className="d-flex flex-wrap gap-2 mb-3 small">
                  <span className="badge bg-secondary">Matched: {previewData.summary?.matched_count ?? 0}</span>
                  <span className="badge bg-success">Eligible: {previewData.summary?.eligible_count ?? 0}</span>
                  <span className="badge bg-warning text-dark">Blocked / Skipped: {previewData.summary?.blocked_count ?? 0}</span>
                </div>

                {(previewData.blocked_records || []).length > 0 && (
                  <div className="mb-3">
                    <div className="small fw-semibold text-danger mb-1">
                      Dependency / Policy Protected Records ({previewData.blocked_records.length} skipped automatically):
                    </div>
                    <div className="table-responsive" style={{ maxHeight: 170, overflowY: "auto" }}>
                      <table className="table table-bordered table-sm mb-0 small">
                        <thead>
                          <tr>
                            <th>Register No</th>
                            <th>Name</th>
                            <th>Protection / Blocker Reason</th>
                          </tr>
                        </thead>
                        <tbody>
                          {previewData.blocked_records.map((b: any) => (
                            <tr key={b.id}>
                              <td><code>{b.registration_number}</code></td>
                              <td>{b.full_name}</td>
                              <td className="text-danger">{(b.block_reasons || []).join("; ")}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {(previewData.eligible_records || []).length > 0 && (
                  <>
                    <div className="small fw-semibold text-success mb-1">
                      Eligible Records ({previewData.eligible_records.length}):{" "}
                      {previewData.eligible_records
                        .slice(0, 12)
                        .map((e: any) => `${e.registration_number} (${e.full_name})`)
                        .join(", ")}
                      {previewData.eligible_records.length > 12 ? ` ... +${previewData.eligible_records.length - 12} more` : ""}
                    </div>
                    <div className="row g-2 mt-2 align-items-end">
                      <div className="col-6 col-md-3">
                        <label className="form-label small mb-1">
                          Type eligible count ({previewData.summary?.eligible_count})
                        </label>
                        <input
                          type="number"
                          className="form-control form-control-sm"
                          value={confirmCountInput}
                          onChange={(e) => setConfirmCountInput(e.target.value)}
                          placeholder={String(previewData.summary?.eligible_count ?? 0)}
                        />
                      </div>
                      {operation === "permanent_delete" && (
                        <div className="col-12 col-md-5">
                          <label className="form-label small mb-1 text-danger">
                            Type <code>PERMANENTLY DELETE</code> (requires password prompt)
                          </label>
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
                          className={`btn btn-sm ucert-btn w-100 ${
                            operation === "permanent_delete" ? "ucert-btn-danger" : "ucert-btn-success"
                          }`}
                          disabled={busy}
                          onClick={executeLifecycle}
                        >
                          {operation === "permanent_delete"
                            ? "Confirm Permanent Deletion"
                            : operation === "restore"
                            ? "Execute Cohort Restore"
                            : "Execute Cohort Archive"}
                        </button>
                      </div>
                    </div>
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      </div>
    </>
  );
};
