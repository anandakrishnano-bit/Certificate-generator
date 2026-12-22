import React, { useCallback, useState } from "react";
import { apiRequest, PortalUser, promptAndReauthenticate, withPortalParam } from "../api/client";
import { AccountSecurityPanel } from "../components/AccountSecurityPanel";
import { DataTable } from "../components/DataTable";
import { InspectionComparisonPanel } from "../components/InspectionComparisonPanel";
import { MasterLifecyclePanel } from "../components/MasterLifecyclePanel";
import { NavItem, PortalShell } from "../components/PortalShell";
import { PaginationControls } from "../components/PaginationControls";
import { QuestionBuilderPanel } from "../components/QuestionBuilderPanel";
import { ServerBackupManager } from "../components/ServerBackupManager";
import { ServerOpsPanel } from "../components/ServerOpsPanel";
import { CmsInlineSpinner, CmsSkeletonTable, CmsTopProgress } from "../components/CmsLoader";
import { usePortalSync } from "../hooks/usePortalSync";

interface AdminPortalProps {
  user: PortalUser;
  onLogout: () => void;
  onUserUpdated: (user: PortalUser) => void;
}

const ADMIN_NAV: NavItem[] = [
  { key: "dashboard", label: "Dashboard", icon: "◔" },
  { key: "approvals", label: "Certificate Approvals", icon: "✓" },
  { key: "users", label: "User & Permission Management", icon: "♟" },
  { key: "excel", label: "Master Excel Database", icon: "⊞" },
  { key: "retention", label: "Data Retention & Deletion", icon: "🗄" },
  { key: "fields", label: "Certificate Fields", icon: "≡" },
  { key: "types", label: "Certificate Types & Events", icon: "▣" },
  { key: "templates", label: "PDF Templates", icon: "▤" },
  { key: "audit", label: "Audit Logs", icon: "⚑" },
  { key: "security", label: "Account, Password & MFA", icon: "⛨" },
  { key: "server-ops", label: "Home Server Ops", icon: "⚙" },
];

export const AdminPortal: React.FC<AdminPortalProps> = ({ user, onLogout, onUserUpdated }) => {
  const [dash, setDash] = useState<any>({});
  const [users, setUsers] = useState<any[]>([]);
  const [workbooks, setWorkbooks] = useState<any[]>([]);
  const [deletedWorkbooks, setDeletedWorkbooks] = useState<any[]>([]);
  const [fields, setFields] = useState<any[]>([]);
  const [categories, setCategories] = useState<any[]>([]);
  const [events, setEvents] = useState<any[]>([]);
  const [certTypes, setCertTypes] = useState<any[]>([]);
  const [templates, setTemplates] = useState<any[]>([]);
  const [auditLogs, setAuditLogs] = useState<any[]>([]);

  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [loadingPage, setLoadingPage] = useState(false);
  const [busyAction, setBusyAction] = useState(false);
  const [userSearch, setUserSearch] = useState("");
  const [includeDeleted, setIncludeDeleted] = useState(false);
  const [resetRequests, setResetRequests] = useState<any[]>([]);
  const [confirmDeleteUser, setConfirmDeleteUser] = useState<any>(null);
  const [userHistory, setUserHistory] = useState<{ user: any; logs: any[] } | null>(null);
  const [connectorData, setConnectorData] = useState<any>(null);
  const [newDeviceName, setNewDeviceName] = useState("");
  const [facets, setFacets] = useState<{ departments: string[]; batches: string[]; graduation_years: number[] }>({
    departments: [],
    batches: [],
    graduation_years: [],
  });
  const [portalConfig, setPortalConfig] = useState<any>({});

  // Certificate Approvals state
  const [adminRequests, setAdminRequests] = useState<any[]>([]);
  const [approvalStatusFilter, setApprovalStatusFilter] = useState("AWAITING_ACTION");
  const [selectedAdminReq, setSelectedAdminReq] = useState<any>(null);
  const [selectedAdminIds, setSelectedAdminIds] = useState<string[]>([]);
  const [adminComments, setAdminComments] = useState("");
  const [adminRejectReason, setAdminRejectReason] = useState("");
  const [revokeReason, setRevokeReason] = useState("");
  const [reissueReason, setReissueReason] = useState("");

  // Create user state (Faculty / Admin accounts; students derive directly from Master Data)
  const [newUser, setNewUser] = useState({
    username: "",
    registration_number: "",
    full_name: "",
    department: "",
    email: "",
    role: "FACULTY",
    password: "",
  });
  const [creatingUser, setCreatingUser] = useState(false);
  const [newFacPerms, setNewFacPerms] = useState({
    can_view_requests: true,
    can_approve: true,
    can_reject: true,
    can_request_info: true,
    can_generate_certificates: true,
    can_request_batch_verification: true,
  });
  const [showNewUserPassword, setShowNewUserPassword] = useState(false);
  const [createdAccountNotice, setCreatedAccountNotice] = useState<{
    username: string;
    role: string;
    oneTimePassword?: string;
  } | null>(null);

  // Excel upload & lazy record viewer / dataset lifecycle
  const [excelFile, setExcelFile] = useState<File | null>(null);
  const [importSummary, setImportSummary] = useState<any>(null);
  const [workbookImpact, setWorkbookImpact] = useState<{ wb: any; impact: any; permanent: boolean } | null>(null);
  const [deleteWbReason, setDeleteWbReason] = useState("");
  const [purgePhrase, setPurgePhrase] = useState("");
  const [viewingWorkbook, setViewingWorkbook] = useState<{ wb: any; headers: string[]; rows: any[]; total: number; page: number; pageSize: number } | null>(null);
  const [wbSearch, setWbSearch] = useState("");
  const [wbRecordsLoading, setWbRecordsLoading] = useState(false);

  // New Certificate Field
  const [newField, setNewField] = useState({ key: "", label: "", category_id: "", data_type: "text", source_column: "" });

  // New Event & Cert Type (populated dynamically from PortalConfiguration & current year)
  const [newEventName, setNewEventName] = useState("");
  const [newEventDept, setNewEventDept] = useState("");
  const [newTypeName, setNewTypeName] = useState("");
  const [newTypeTemplateId, setNewTypeTemplateId] = useState("");
  const [newTypeEventId, setNewTypeEventId] = useState("");
  const [numPrefix, setNumPrefix] = useState("");
  const [numDept, setNumDept] = useState("");
  const [numCode, setNumCode] = useState("");
  const [numYear, setNumYear] = useState(() => String(new Date().getFullYear()));
  const [numSpaced, setNumSpaced] = useState(false);
  const [tplFile, setTplFile] = useState<File | null>(null);
  const [editingTpl, setEditingTpl] = useState<any>(null);
  const [newPlaceholderKey, setNewPlaceholderKey] = useState("");
  const [previewValues, setPreviewValues] = useState<Record<string, string>>({});
  const [previewResult, setPreviewResult] = useState<any>(null);

  const syncAdminData = useCallback(async (tab: string, signal?: AbortSignal, silent = false) => {
    if (!silent) setLoadingPage(true);
    try {
      const qs = new URLSearchParams();
      if (userSearch) qs.set("q", userSearch);
      if (includeDeleted) qs.set("include_deleted", "true");
      const apiStatus = approvalStatusFilter && approvalStatusFilter !== "AWAITING_ACTION" ? approvalStatusFilter : "";
      const reqUrl = `/api/admin/certificate-requests/${apiStatus ? `?status=${apiStatus}` : ""}`;

      const reqOpts = { signal, silentBackground: silent };
      if (tab === "approvals") {
        const reqs = await apiRequest(reqUrl, reqOpts);
        setAdminRequests(reqs.results || []);
      } else if (tab === "users") {
        const [u, pr] = await Promise.all([
          apiRequest(`/api/admin/users/?${qs.toString()}`, reqOpts),
          apiRequest("/api/admin/password-reset-requests/", reqOpts),
        ]);
        setUsers(u.results || []);
        setResetRequests(pr.results || []);
      } else if (tab === "excel") {
        const [w, conn] = await Promise.all([
          apiRequest("/api/admin/workbooks/?include_deleted=true", reqOpts),
          apiRequest("/api/admin/connector/", reqOpts),
        ]);
        setWorkbooks(w.active_workbooks || w.results || []);
        setDeletedWorkbooks(w.deleted_workbooks || []);
        setConnectorData(conn);
      } else if (tab === "fields") {
        const [f, c] = await Promise.all([
          apiRequest("/api/admin/fields/", reqOpts),
          apiRequest("/api/admin/field-categories/", reqOpts),
        ]);
        setFields(f.results || []);
        setCategories(c.results || []);
      } else if (tab === "types") {
        const [e, ct, t, pcfg, fc] = await Promise.all([
          apiRequest("/api/admin/events/", reqOpts),
          apiRequest("/api/admin/certificate-types/", reqOpts),
          apiRequest("/api/admin/templates/", reqOpts),
          apiRequest("/api/admin/portal-config/", reqOpts),
          apiRequest("/api/admin/master-records/facets/", reqOpts),
        ]);
        setEvents(e.results || []);
        setCertTypes(ct.results || []);
        setTemplates(t.results || []);
        setPortalConfig(pcfg);
        setFacets(fc);
        setNumPrefix((p) => p || pcfg.institution_code || "");
        setNumDept((p) => p || pcfg.default_department_code || "");
      } else if (tab === "templates") {
        const [t, fc] = await Promise.all([
          apiRequest("/api/admin/templates/", reqOpts),
          apiRequest("/api/admin/master-records/facets/", reqOpts),
        ]);
        setTemplates(t.results || []);
        setFacets(fc);
      } else if (tab === "retention") {
        const fc = await apiRequest("/api/admin/master-records/facets/", reqOpts);
        setFacets(fc);
      } else if (tab === "audit") {
        const a = await apiRequest("/api/admin/audit-logs/", reqOpts);
        setAuditLogs(a.results || []);
      } else if (tab === "security" || tab === "server-ops") {
        const me = await apiRequest<{ user: PortalUser }>("/api/auth/me/", reqOpts);
        if (me?.user) onUserUpdated(me.user);
      } else {
        const [d, u, reqs, pcfg, fc] = await Promise.all([
          apiRequest("/api/admin/dashboard/", reqOpts),
          apiRequest(`/api/admin/users/?${qs.toString()}`, reqOpts),
          apiRequest(reqUrl, reqOpts),
          apiRequest("/api/admin/portal-config/", reqOpts),
          apiRequest("/api/admin/master-records/facets/", reqOpts),
        ]);
        setDash(d);
        setUsers(u.results || []);
        setAdminRequests(reqs.results || []);
        setPortalConfig(pcfg);
        setFacets(fc);
        setNumPrefix((p) => p || pcfg.institution_code || "");
        setNumDept((p) => p || pcfg.default_department_code || "");

        const [w, f, c, e, ct, t, a, pr, conn] = await Promise.all([
          apiRequest("/api/admin/workbooks/?include_deleted=true", reqOpts),
          apiRequest("/api/admin/fields/", reqOpts),
          apiRequest("/api/admin/field-categories/", reqOpts),
          apiRequest("/api/admin/events/", reqOpts),
          apiRequest("/api/admin/certificate-types/", reqOpts),
          apiRequest("/api/admin/templates/", reqOpts),
          apiRequest("/api/admin/audit-logs/", reqOpts),
          apiRequest("/api/admin/password-reset-requests/", reqOpts),
          apiRequest("/api/admin/connector/", reqOpts),
        ]);
        setWorkbooks(w.active_workbooks || w.results || []);
        setDeletedWorkbooks(w.deleted_workbooks || []);
        setFields(f.results || []);
        setCategories(c.results || []);
        setEvents(e.results || []);
        setCertTypes(ct.results || []);
        setTemplates(t.results || []);
        setAuditLogs(a.results || []);
        setResetRequests(pr.results || []);
        setConnectorData(conn);
      }
    } catch (e: any) {
      if (!e?.isAborted) {
        setErr(e?.message || "Failed to load administrator data.");
      }
      throw e;
    } finally {
      if (!silent) setLoadingPage(false);
    }
  }, [userSearch, includeDeleted, approvalStatusFilter, onUserUpdated]);

  const { activeNav, setActiveNav, lastSyncedAt, refreshNow } = usePortalSync(
    ADMIN_NAV.map((n) => n.key),
    "dashboard",
    syncAdminData
  );

  const loadAll = () => refreshNow(false).catch(() => {});

  const handleUploadExcel = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!excelFile) return;
    setErr("");
    setMsg("");
    try {
      const fd = new FormData();
      fd.append("file", excelFile);
      const up = await apiRequest<{ workbook: any }>("/api/admin/workbooks/", { method: "POST", body: fd });
      const sheet = up.workbook.sheet_names?.[0] || "";
      const summary = await apiRequest(`/api/admin/workbooks/${up.workbook.id}/import/`, {
        method: "POST",
        body: JSON.stringify({ sheet_name: sheet }),
      });
      setImportSummary(summary);
      setMsg(`Imported ${summary.valid_rows} valid rows. Discovered ${summary.newly_discovered_fields.length} new field(s).`);
      await loadAll();
    } catch (e: any) {
      setErr(e.message);
    }
  };

  const toggleFieldBool = async (f: any, prop: string) => {
    setErr("");
    try {
      await apiRequest(`/api/admin/fields/${f.id}/`, {
        method: "PATCH",
        body: JSON.stringify({ [prop]: !f[prop] }),
      });
      await loadAll();
    } catch (e: any) {
      setErr(e.message);
    }
  };

  const toggleFacultyPerm = async (u: any, perm: string) => {
    setErr("");
    try {
      const cur = u.faculty_permissions || {};
      await apiRequest(`/api/admin/users/${u.id}/permissions/`, {
        method: "PUT",
        body: JSON.stringify({ [perm]: !cur[perm] }),
      });
      await loadAll();
    } catch (e: any) {
      setErr(e.message);
    }
  };

  const toggleStudentDownload = async (certId: string, enabled: boolean) => {
    setBusyAction(true);
    setErr("");
    setMsg("");
    try {
      const res = await apiRequest<{ request: any }>(
        `/api/certificates/${certId}/download-permission/`,
        {
          method: "POST",
          body: JSON.stringify({ enabled }),
        }
      );
      if (selectedAdminReq?.id === res.request?.id) {
        setSelectedAdminReq((prev: any) => ({
          ...res.request,
          verification_report: res.request?.verification_report ?? prev?.verification_report,
          student_master_fields: res.request?.student_master_fields ?? prev?.student_master_fields,
        }));
      }
      setMsg(`Student Download ${enabled ? "Enabled" : "Disabled"} for ${res.request?.issued_certificate?.certificate_number}.`);
      await loadAll();
    } catch (e: any) {
      setErr(e?.message || "Failed to update student download permission.");
    } finally {
      setBusyAction(false);
    }
  };

  const openWorkbookRecords = async (wbId: string, pageNum = 1, queryText = wbSearch) => {
    setWbRecordsLoading(true);
    setErr("");
    try {
      const qs = new URLSearchParams({ page: String(pageNum), page_size: "20" });
      if (queryText.trim()) qs.set("q", queryText.trim());
      const res = await apiRequest<any>(`/api/admin/workbooks/${wbId}/records/?${qs.toString()}`);
      setViewingWorkbook({
        wb: res.workbook,
        headers: res.headers || [],
        rows: res.results || [],
        total: res.total || 0,
        page: res.page || 1,
        pageSize: res.page_size || 20,
      });
    } catch (e: any) {
      setErr(e?.message || "Failed to load records for this Excel dataset.");
    } finally {
      setWbRecordsLoading(false);
    }
  };

  const promptWorkbookDelete = async (wb: any, permanent: boolean) => {
    setErr("");
    setMsg("");
    setDeleteWbReason("");
    setPurgePhrase("");
    try {
      const res = await apiRequest<{ wb?: any; workbook?: any; impact: any }>(`/api/admin/workbooks/${wb.id}/`);
      setWorkbookImpact({ wb: res.workbook || wb, impact: res.impact, permanent });
    } catch (e: any) {
      setErr(e?.message || "Failed to check dataset deletion impact.");
    }
  };

  return (
    <PortalShell
      user={user}
      navItems={ADMIN_NAV}
      activeKey={activeNav}
      onSelectNav={(k) => {
        setActiveNav(k);
        setMsg("");
        setErr("");
      }}
      onLogout={onLogout}
      lastSyncedAt={lastSyncedAt}
    >
      <CmsTopProgress active={loadingPage || busyAction} />
      {err && (
        <div className="alert alert-danger rounded-0 py-2 d-flex flex-wrap justify-content-between align-items-center gap-2">
          <span>{err}</span>
          <button type="button" className="btn btn-sm btn-outline-danger cms-btn" onClick={loadAll}>
            Retry
          </button>
        </div>
      )}
      {msg && <div className="alert alert-success rounded-0 py-2">{msg}</div>}

      {activeNav === "dashboard" && (
        <>
          <div className="cms-kpi-grid mb-3">
            <div className="cms-kpi-card warn">
              <div className="cms-kpi-label">Pending Faculty Review</div>
              <div className="cms-kpi-value">{dash.pending_requests ?? 0}</div>
            </div>
            <div className="cms-kpi-card warn">
              <div className="cms-kpi-label">Pending Admin Approval</div>
              <div className="cms-kpi-value">{dash.pending_admin_approval ?? 0}</div>
            </div>
            <div className="cms-kpi-card ok">
              <div className="cms-kpi-label">Approved Ready</div>
              <div className="cms-kpi-value">{dash.approved_requests ?? 0}</div>
            </div>
            <div className="cms-kpi-card ok">
              <div className="cms-kpi-label">Issued Certificates</div>
              <div className="cms-kpi-value">{dash.certificates_issued ?? 0}</div>
            </div>
            <div className="cms-kpi-card">
              <div className="cms-kpi-label">Active Master Records</div>
              <div className="cms-kpi-value">{dash.active_master_records ?? facets.departments?.length ?? 0}</div>
            </div>
            <div className="cms-kpi-card">
              <div className="cms-kpi-label">Archived Master Records</div>
              <div className="cms-kpi-value">{dash.archived_master_records ?? 0}</div>
            </div>
            <div className="cms-kpi-card">
              <div className="cms-kpi-label">Faculty Accounts</div>
              <div className="cms-kpi-value">{dash.total_faculty ?? 0}</div>
            </div>
            <div className="cms-kpi-card">
              <div className="cms-kpi-label">Active Cert Types</div>
              <div className="cms-kpi-value">{dash.active_certificate_types ?? 0}</div>
            </div>
          </div>

          <div className="row g-3">
            <div className="col-12 col-lg-5">
              <div className="cms-box">
                <div className="cms-box-header">
                  <span>Portal Overview & Quick Controls</span>
                </div>
                <div className="cms-box-body p-2">
                  <table className="cms-kv-table">
                    <tbody>
                      <tr>
                        <td className="cms-kv-label">Institution</td>
                        <td>
                          {portalConfig.institution_name || "University Certificate Portal"}
                          {portalConfig.institution_code ? ` (${portalConfig.institution_code})` : ""}
                        </td>
                      </tr>
                      <tr><td className="cms-kv-label">Student Portal Accounts</td><td>{dash.total_students ?? 0}</td></tr>
                      <tr><td className="cms-kv-label">Pending Faculty Review</td><td>{dash.pending_requests ?? 0}</td></tr>
                      <tr><td className="cms-kv-label">Pending Admin Approval</td><td>{dash.pending_admin_approval ?? 0}</td></tr>
                      <tr><td className="cms-kv-label">Rejected Requests</td><td>{dash.rejected_requests ?? 0}</td></tr>
                      <tr><td className="cms-kv-label">Issued Certificates</td><td>{dash.certificates_issued ?? 0}</td></tr>
                    </tbody>
                  </table>
                  <div className="d-flex flex-wrap gap-2 mt-2">
                    <button type="button" className="btn btn-sm cms-btn cms-btn-primary" onClick={() => setActiveNav("approvals")}>
                      Review Approvals →
                    </button>
                    <button type="button" className="btn btn-sm btn-outline-secondary cms-btn" onClick={() => setActiveNav("retention")}>
                      Master Data Retention →
                    </button>
                    <button type="button" className="btn btn-sm btn-outline-secondary cms-btn" onClick={() => setActiveNav("server-ops")}>
                      Service Health →
                    </button>
                  </div>
                </div>
              </div>
            </div>

            <div className="col-12 col-lg-7">
              <DataTable<any>
                title="Recent Administrative Activity"
                rows={dash.recent_activity || []}
                rowKey={(r) => r.id}
                columns={[
                  { key: "timestamp", header: "Time", render: (r) => <span className="small text-nowrap">{r.timestamp?.slice(0, 19).replace("T", " ")}</span> },
                  {
                    key: "actor",
                    header: "Actor",
                    render: (r) => (
                      <div>
                        <span className="fw-semibold">{r.actor || "System"}</span>{" "}
                        <span className="small text-muted">({r.role || "SYSTEM"})</span>
                      </div>
                    ),
                  },
                  { key: "action", header: "Event", render: (r) => <code className="small">{r.action}</code> },
                  {
                    key: "success",
                    header: "Outcome",
                    render: (r) => (
                      <span className={`cms-badge ${r.success ? "cms-badge-ok" : "cms-badge-danger"}`}>
                        {r.success ? "Success" : "Denied"}
                      </span>
                    ),
                  },
                ]}
              />
            </div>
          </div>
        </>
      )}

      {activeNav === "approvals" && (
        <>
          <div className="d-flex gap-1 flex-wrap mb-2 align-items-center">
            {(
              [
                ["AWAITING_ACTION", "Awaiting Action"],
                ["UNDER_REVIEW", "Under Review"],
                ["PENDING_ADMIN_APPROVAL", "Pending Admin"],
                ["ADMIN_APPROVED", "Admin Approved"],
                ["APPROVED", "Approved"],
                ["ISSUED", "Issued"],
                ["REJECTED", "Rejected"],
                ["REVOKED", "Revoked"],
                ["", "All Requests"],
              ] as const
            ).map(([st, lbl]) => (
              <button
                key={st || "all"}
                type="button"
                className={`btn btn-sm cms-btn ${approvalStatusFilter === st ? "cms-btn-primary" : "btn-outline-secondary"}`}
                onClick={async () => {
                  setApprovalStatusFilter(st);
                  setErr("");
                  try {
                    const apiSt = st && st !== "AWAITING_ACTION" ? st : "";
                    const res = await apiRequest<{ results: any[] }>(
                      `/api/admin/certificate-requests/${apiSt ? `?status=${apiSt}` : ""}`
                    );
                    setAdminRequests(res.results || []);
                  } catch (e: any) {
                    setErr(e?.message || "Failed to load certificate requests.");
                  }
                }}
              >
                {lbl}
              </button>
            ))}
            {selectedAdminIds.length > 0 && (
              <button
                type="button"
                className="btn btn-sm cms-btn cms-btn-success ms-auto"
                disabled={busyAction}
                onClick={async () => {
                  setBusyAction(true);
                  setErr("");
                  try {
                    const res = await apiRequest<{ succeeded: any[]; failed: any[] }>(
                      "/api/admin/certificate-requests/batch-generate/",
                      { method: "POST", body: JSON.stringify({ request_ids: selectedAdminIds }) }
                    );
                    setMsg(`Batch Generate: ${res.succeeded.length} issued, ${res.failed.length} skipped/failed.`);
                    setSelectedAdminIds([]);
                    await loadAll();
                  } catch (e: any) {
                    setErr(e.message);
                  } finally {
                    setBusyAction(false);
                  }
                }}
              >
                {busyAction ? <CmsInlineSpinner label="Generating..." /> : `Batch Generate Selected (${selectedAdminIds.length})`}
              </button>
            )}
          </div>

          {selectedAdminReq && (
            <div className="cms-box mb-3">
              <div className="cms-box-header">
                <span>Inspect Application — {selectedAdminReq.reference_number} ({selectedAdminReq.status_label})</span>
                <button type="button" className="btn btn-sm btn-light cms-btn" onClick={() => setSelectedAdminReq(null)}>
                  Close
                </button>
              </div>
              <div className="cms-box-body">
                <InspectionComparisonPanel requestData={selectedAdminReq} />

                <div className="row g-3 mb-3">
                  <div className="col-md-6">
                    <h6 className="fw-bold border-bottom pb-1">Reviewer Notes</h6>
                    <table className="cms-kv-table mb-0">
                      <tbody>
                        <tr><td className="cms-kv-label">Faculty Remarks</td><td>{selectedAdminReq.faculty_comments || "—"}</td></tr>
                        <tr><td className="cms-kv-label">Admin Comments</td><td>{selectedAdminReq.admin_comments || "—"}</td></tr>
                        <tr><td className="cms-kv-label">Internal Notes</td><td>{selectedAdminReq.internal_notes || "—"}</td></tr>
                      </tbody>
                    </table>
                  </div>
                  <div className="col-md-6">
                    <h6 className="fw-bold border-bottom pb-1">Decision & Approval History</h6>
                    {(selectedAdminReq.approval_history_json || []).length === 0 ? (
                      <div className="small text-muted">No approval history recorded yet.</div>
                    ) : (
                      <ul className="small mb-0 ps-3">
                        {selectedAdminReq.approval_history_json.map((h: any, i: number) => (
                          <li key={i}>
                            <strong>{h.action}</strong> by {h.actor_name} ({h.actor_role}) — {h.timestamp?.slice(0, 19).replace("T", " ")}
                            {h.reason ? ` — "${h.reason}"` : ""}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>

                <div className="row g-2 mb-2">
                  <div className="col-md-3">
                    <input className="form-control form-control-sm" placeholder="Admin Comments (optional)" value={adminComments} onChange={(e) => setAdminComments(e.target.value)} />
                  </div>
                  <div className="col-md-3">
                    <input className="form-control form-control-sm" placeholder="Rejection Reason (required to Reject)" value={adminRejectReason} onChange={(e) => setAdminRejectReason(e.target.value)} />
                  </div>
                  <div className="col-md-3">
                    <input className="form-control form-control-sm" placeholder="Revocation Reason" value={revokeReason} onChange={(e) => setRevokeReason(e.target.value)} />
                  </div>
                  <div className="col-md-3">
                    <input className="form-control form-control-sm" placeholder="Reissue Reason" value={reissueReason} onChange={(e) => setReissueReason(e.target.value)} />
                  </div>
                </div>

                <div className="d-flex gap-2 flex-wrap align-items-center">
                  {(["approve", "under_review", "reject", "request_info", "return_to_faculty"] as const).map((dec) => {
                    const adminCanDecide = [
                      "SUBMITTED",
                      "UNDER_REVIEW",
                      "ADDITIONAL_INFO_REQUIRED",
                      "FACULTY_APPROVED",
                      "PENDING_ADMIN_APPROVAL",
                    ].includes(selectedAdminReq.status);
                    const isDecDisabled =
                      busyAction ||
                      !adminCanDecide ||
                      (dec === "under_review" && selectedAdminReq.status === "UNDER_REVIEW");
                    return (
                    <button
                      key={dec}
                      type="button"
                      className={`btn btn-sm cms-btn ${
                        dec === "approve"
                          ? "cms-btn-success"
                          : dec === "reject"
                          ? "cms-btn-danger"
                          : dec === "under_review"
                          ? "btn-warning cms-btn-warning"
                          : "btn-outline-secondary"
                      }`}
                      disabled={isDecDisabled}
                      onClick={async () => {
                        if (isDecDisabled) return;
                        if (dec === "approve") {
                          const mm = selectedAdminReq.verification_report?.summary?.mismatches ?? 0;
                          const confirmMsg =
                            mm > 0
                              ? `Warning: ${mm} Master Data mismatch(es) detected. Confirm approving ${selectedAdminReq.reference_number}?`
                              : `Confirm approving ${selectedAdminReq.reference_number} for ${selectedAdminReq.student_name}?`;
                          if (!window.confirm(confirmMsg)) return;
                        } else if (dec === "reject") {
                          if (!adminRejectReason.trim() && !adminComments.trim()) {
                            setErr("Enter a Rejection Reason before rejecting this application.");
                            return;
                          }
                          if (!window.confirm(`Confirm rejecting ${selectedAdminReq.reference_number}?`)) return;
                        }
                        setBusyAction(true);
                        setErr("");
                        try {
                          const res = await apiRequest<{ request: any }>(
                            `/api/admin/certificate-requests/${selectedAdminReq.id}/decision/`,
                            {
                              method: "POST",
                              body: JSON.stringify({
                                decision: dec,
                                comments: adminComments,
                                rejection_reason: adminRejectReason,
                                version: selectedAdminReq.version,
                              }),
                            }
                          );
                          setSelectedAdminReq((prev: any) => ({
                            ...res.request,
                            verification_report: res.request?.verification_report ?? prev?.verification_report,
                            student_master_fields: res.request?.student_master_fields ?? prev?.student_master_fields,
                          }));
                          setMsg(`Updated: ${res.request.status_label}`);
                          await loadAll();
                        } catch (e: any) {
                          setErr(e.message);
                        } finally {
                          setBusyAction(false);
                        }
                      }}
                    >
                      {dec === "approve"
                        ? "Approve"
                        : dec === "under_review"
                        ? "Under Review"
                        : dec === "reject"
                        ? "Reject"
                        : dec === "request_info"
                        ? "Request Info"
                        : "Return to Faculty"}
                    </button>
                    );
                  })}

                  {!selectedAdminReq.issued_certificate && (() => {
                    const adminCanGenerate =
                      ["APPROVED", "ADMIN_APPROVED", "GENERATION_PENDING", "REVOKED"].includes(
                        selectedAdminReq.status
                      );
                    return (
                    <button
                      type="button"
                      className="btn btn-sm cms-btn cms-btn-primary"
                      disabled={busyAction || !adminCanGenerate}
                      onClick={async () => {
                        setBusyAction(true);
                        setErr("");
                        try {
                          const res = await apiRequest<{ request: any }>(
                            `/api/admin/certificate-requests/${selectedAdminReq.id}/generate/`,
                            { method: "POST" }
                          );
                          setSelectedAdminReq((prev: any) => ({
                            ...res.request,
                            verification_report: res.request?.verification_report ?? prev?.verification_report,
                            student_master_fields: res.request?.student_master_fields ?? prev?.student_master_fields,
                          }));
                          setMsg(`Issued: ${res.request.issued_certificate?.certificate_number} (Student self-download starts Disabled by default).`);
                          await loadAll();
                        } catch (e: any) {
                          setErr(e.message);
                        } finally {
                          setBusyAction(false);
                        }
                      }}
                    >
                      Generate & Issue Certificate
                    </button>
                    );
                  })()}

                  {selectedAdminReq.issued_certificate && !selectedAdminReq.issued_certificate.is_revoked && (
                    <>
                      <span className={`cms-badge ${selectedAdminReq.issued_certificate.student_download_enabled ? "cms-badge-ok" : "cms-badge-warn"}`}>
                        Student Download: {selectedAdminReq.issued_certificate.student_download_enabled ? "Enabled" : "Disabled"}
                      </span>
                      <button
                        type="button"
                        className={`btn btn-sm cms-btn ${selectedAdminReq.issued_certificate.student_download_enabled ? "btn-outline-danger" : "cms-btn-success"}`}
                        disabled={busyAction}
                        onClick={() =>
                          toggleStudentDownload(
                            selectedAdminReq.issued_certificate.id,
                            !selectedAdminReq.issued_certificate.student_download_enabled
                          )
                        }
                      >
                        {selectedAdminReq.issued_certificate.student_download_enabled
                          ? "Disable Student Download"
                          : "Enable Student Download"}
                      </button>
                      <a
                        className="btn btn-sm cms-btn cms-btn-primary"
                        href={withPortalParam(`/api/certificates/${selectedAdminReq.issued_certificate.id}/download/`)}
                      >
                        Preview / Download ({selectedAdminReq.issued_certificate.certificate_number})
                      </a>
                      <button
                        type="button"
                        className="btn btn-sm cms-btn cms-btn-danger"
                        disabled={busyAction}
                        onClick={async () => {
                          if (!window.confirm(`Confirm revoking certificate ${selectedAdminReq.issued_certificate.certificate_number}?`)) return;
                          setBusyAction(true);
                          setErr("");
                          try {
                            const res = await apiRequest<{ request: any }>(
                              `/api/admin/certificates/${selectedAdminReq.issued_certificate.id}/revoke/`,
                              { method: "POST", body: JSON.stringify({ reason: revokeReason }) }
                            );
                            setSelectedAdminReq((prev: any) => ({
                            ...res.request,
                            verification_report: res.request?.verification_report ?? prev?.verification_report,
                            student_master_fields: res.request?.student_master_fields ?? prev?.student_master_fields,
                          }));
                            setMsg("Certificate revoked.");
                            await loadAll();
                          } catch (e: any) {
                            setErr(e.message);
                          } finally {
                            setBusyAction(false);
                          }
                        }}
                      >
                        Revoke Certificate
                      </button>
                    </>
                  )}

                  {selectedAdminReq.issued_certificate && (
                    <button
                      type="button"
                      className="btn btn-sm btn-outline-warning cms-btn"
                      disabled={busyAction}
                      onClick={async () => {
                        setBusyAction(true);
                        setErr("");
                        try {
                          const res = await apiRequest<{ request: any }>(
                            `/api/admin/certificate-requests/${selectedAdminReq.id}/generate/`,
                            { method: "POST", body: JSON.stringify({ reissue: true, reissue_reason: reissueReason }) }
                          );
                          setSelectedAdminReq((prev: any) => ({
                            ...res.request,
                            verification_report: res.request?.verification_report ?? prev?.verification_report,
                            student_master_fields: res.request?.student_master_fields ?? prev?.student_master_fields,
                          }));
                          setMsg(`Reissued: ${res.request.issued_certificate?.certificate_number}`);
                          await loadAll();
                        } catch (e: any) {
                          setErr(e.message);
                        } finally {
                          setBusyAction(false);
                        }
                      }}
                    >
                      Controlled Reissue
                    </button>
                  )}
                </div>
              </div>
            </div>
          )}

          <DataTable
            title="Certificate Approvals & Issuance Authority"
            rows={adminRequests.filter((r) => {
              if (approvalStatusFilter === "AWAITING_ACTION") {
                return ["SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED", "FACULTY_APPROVED", "PENDING_ADMIN_APPROVAL"].includes(r.status);
              }
              return true;
            })}
            rowKey={(r) => r.id}
            columns={[
              {
                key: "sel",
                header: "Select",
                render: (r) =>
                  !r.issued_certificate && (r.status === "ADMIN_APPROVED" || r.status === "APPROVED") ? (
                    <input
                      type="checkbox"
                      checked={selectedAdminIds.includes(r.id)}
                      onChange={(e) =>
                        setSelectedAdminIds((prev) =>
                          e.target.checked ? [...prev, r.id] : prev.filter((x) => x !== r.id)
                        )
                      }
                    />
                  ) : (
                    "-"
                  ),
              },
              {
                key: "student",
                header: "Student (Master Data)",
                render: (r) => (
                  <div>
                    <div className="fw-semibold">{r.student_name}</div>
                    <div className="small text-muted">
                      <code>{r.registration_number}</code>
                      {r.department ? ` · ${r.department}` : ""}
                      {r.batch_label ? ` · ${r.batch_label}` : ""}
                    </div>
                  </div>
                ),
              },
              {
                key: "certificate_type_name",
                header: "Certificate Request",
                render: (r) => (
                  <div>
                    <div className="fw-semibold">{r.certificate_type_name}</div>
                    <div className="small text-muted">
                      <code>{r.reference_number}</code> · {r.submitted_at?.slice(0, 10)}
                    </div>
                  </div>
                ),
              },
              {
                key: "status_label",
                header: "Approval Stage",
                render: (r) => (
                  <span
                    className={`cms-badge ${
                      r.status === "ISSUED" || r.status === "APPROVED" || r.status === "ADMIN_APPROVED"
                        ? "cms-badge-ok"
                        : r.status === "REJECTED" || r.status === "REVOKED"
                        ? "cms-badge-danger"
                        : r.status === "PENDING_ADMIN_APPROVAL" || r.status === "UNDER_REVIEW"
                        ? "cms-badge-warn"
                        : "cms-badge-pending"
                    }`}
                  >
                    {r.status_label}
                  </span>
                ),
              },
              {
                key: "cert_no",
                header: "Certificate & Download",
                render: (r) =>
                  r.issued_certificate?.certificate_number ? (
                    <div>
                      <code className="small d-block">{r.issued_certificate.certificate_number}</code>
                      {!r.issued_certificate.is_revoked && (
                        <span className={`cms-badge mt-1 ${r.issued_certificate.student_download_enabled ? "cms-badge-ok" : "cms-badge-warn"}`}>
                          Student Download: {r.issued_certificate.student_download_enabled ? "Enabled" : "Disabled"}
                        </span>
                      )}
                    </div>
                  ) : (
                    <span className="small text-muted">Pending Issuance</span>
                  ),
              },
              {
                key: "open",
                header: "Action",
                render: (r) => (
                  <div className="d-flex gap-1 flex-wrap align-items-center">
                    <button
                      type="button"
                      className="btn btn-sm cms-btn cms-btn-primary"
                      onClick={async () => {
                        const det = await apiRequest<{ request: any }>(`/api/admin/certificate-requests/${r.id}/`);
                        setSelectedAdminReq(det.request);
                        setAdminComments(det.request.admin_comments || "");
                        setAdminRejectReason(det.request.rejection_reason || "");
                      }}
                    >
                      Inspect
                    </button>
                    {r.issued_certificate && !r.issued_certificate.is_revoked && (
                      <button
                        type="button"
                        className={`btn btn-sm cms-btn ${r.issued_certificate.student_download_enabled ? "btn-outline-danger" : "cms-btn-success"}`}
                        disabled={busyAction}
                        onClick={() =>
                          toggleStudentDownload(
                            r.issued_certificate.id,
                            !r.issued_certificate.student_download_enabled
                          )
                        }
                      >
                        {r.issued_certificate.student_download_enabled ? "Disable Download" : "Enable Download"}
                      </button>
                    )}
                  </div>
                ),
              },
            ]}
          />
        </>
      )}

      {activeNav === "users" && (
        <>
          {/* 1. Users & Granular Faculty Permissions (Top) */}
          {confirmDeleteUser && (
            <div className="alert alert-warning rounded-0 border border-danger mb-3">
              <div className="fw-bold mb-1">
                Confirm Account Deletion: {confirmDeleteUser.full_name || confirmDeleteUser.username} ({confirmDeleteUser.role})
              </div>
              <div className="small mb-2">
                ID: <code>{confirmDeleteUser.registration_number || confirmDeleteUser.username}</code>. Soft deletion deactivates
                the account, revokes active sessions, preserves historical certificate &amp; audit records, and immediately frees
                this identifier for future accounts.
              </div>
              <div className="d-flex gap-2">
                <button
                  type="button"
                  className="btn btn-sm cms-btn cms-btn-danger"
                  disabled={busyAction}
                  onClick={async () => {
                    setBusyAction(true);
                    setErr("");
                    try {
                      const res = await apiRequest<{ detail: string }>(`/api/admin/users/${confirmDeleteUser.id}/`, {
                        method: "DELETE",
                      });
                      setMsg(res.detail);
                      setConfirmDeleteUser(null);
                      await loadAll();
                    } catch (e: any) {
                      setErr(e.message);
                    } finally {
                      setBusyAction(false);
                    }
                  }}
                >
                  {busyAction ? <CmsInlineSpinner label="Deleting..." /> : "Confirm Soft Delete"}
                </button>
                <button
                  type="button"
                  className="btn btn-sm btn-outline-danger cms-btn"
                  disabled={busyAction}
                  onClick={async () => {
                    setBusyAction(true);
                    setErr("");
                    try {
                      const execPermDelete = () =>
                        apiRequest<{ detail: string }>(`/api/admin/users/${confirmDeleteUser.id}/?permanent=true`, {
                          method: "DELETE",
                        });
                      let res: { detail: string };
                      try {
                        res = await execPermDelete();
                      } catch (e: any) {
                        if (e?.data?.reauth_required) {
                          const ok = await promptAndReauthenticate(`permanently delete account ${confirmDeleteUser.username}`, user.mfa_enabled);
                          if (!ok) return;
                          res = await execPermDelete();
                        } else {
                          throw e;
                        }
                      }
                      setMsg(res.detail);
                      setConfirmDeleteUser(null);
                      await loadAll();
                    } catch (e: any) {
                      setErr(e.message);
                    } finally {
                      setBusyAction(false);
                    }
                  }}
                >
                  Permanent Delete (If No History)
                </button>
                <button type="button" className="btn btn-sm btn-secondary cms-btn" onClick={() => setConfirmDeleteUser(null)}>
                  Cancel
                </button>
              </div>
            </div>
          )}

          {userHistory && (
            <div className="cms-box mb-3">
              <div className="cms-box-header">
                <span>Account History: {userHistory.user.full_name || userHistory.user.username}</span>
                <button type="button" className="btn btn-sm btn-light cms-btn" onClick={() => setUserHistory(null)}>Close</button>
              </div>
              <div className="cms-box-body p-2">
                <ul className="small mb-0 ps-3">
                  {userHistory.logs.map((l) => (
                    <li key={l.id}>{l.timestamp.slice(0, 19).replace("T", " ")} — <strong>{l.action}</strong> ({l.success ? "OK" : "FAIL"})</li>
                  ))}
                </ul>
              </div>
            </div>
          )}

          <div className="small text-muted mb-2">
            Manages Faculty and Administrator accounts. Student records and identities come exclusively from Master Excel Database &amp; Data Retention.
          </div>
          <div className="d-flex gap-2 align-items-center mb-2 flex-wrap">
            <input
              type="text"
              className="form-control form-control-sm"
              style={{ maxWidth: 280 }}
              placeholder="Search name, reg no, username, email..."
              value={userSearch}
              onChange={(e) => setUserSearch(e.target.value)}
            />
            <label className="form-check-label small d-flex align-items-center gap-1">
              <input type="checkbox" checked={includeDeleted} onChange={(e) => setIncludeDeleted(e.target.checked)} />
              Include Deleted
            </label>
            <button type="button" className="btn btn-sm cms-btn cms-btn-primary" onClick={() => loadAll()}>
              Search
            </button>
          </div>

          {loadingPage ? (
            <div className="cms-box p-3 mb-3"><CmsSkeletonTable rows={5} cols={5} /></div>
          ) : (
            <DataTable
              title="Users & Granular Faculty Permissions"
              rows={users}
              rowKey={(r) => r.id}
              columns={[
                { key: "registration_number", header: "ID / Reg No", render: (u) => u.registration_number || u.username },
                { key: "full_name", header: "Name", render: (u) => u.full_name },
                { key: "role", header: "Role", render: (u) => u.role },
                { key: "department", header: "Dept", render: (u) => u.department },
                {
                  key: "perms",
                  header: "Faculty Permissions",
                  render: (u) =>
                    u.role === "FACULTY" ? (
                      <div className="d-flex gap-1 flex-wrap">
                        {(
                          [
                            ["can_view_requests", "View"],
                            ["can_approve", "Approve"],
                            ["can_reject", "Reject"],
                            ["can_generate_certificates", "Generate"],
                            ["can_manage_templates", "Templates"],
                            ["can_manage_questions", "Questions"],
                            ["can_request_batch_verification", "Batch Verify"],
                          ] as const
                        ).map(([pkey, lbl]) => (
                          <button
                            key={pkey}
                            type="button"
                            className={`btn btn-sm cms-btn ${
                              u.faculty_permissions?.[pkey] ? "cms-btn-success" : "btn-outline-secondary"
                            }`}
                            onClick={() => toggleFacultyPerm(u, pkey)}
                          >
                            {lbl}
                          </button>
                        ))}
                      </div>
                    ) : (
                      "-"
                    ),
                },
                {
                  key: "status",
                  header: "Account Actions",
                  render: (u) => (
                    <div className="d-flex gap-1 flex-wrap">
                      {u.is_deleted ? (
                        <button
                          type="button"
                          className="btn btn-sm cms-btn cms-btn-success"
                          onClick={async () => {
                            await apiRequest(`/api/admin/users/${u.id}/restore/`, { method: "POST" });
                            setMsg(`Restored ${u.username}.`);
                            await loadAll();
                          }}
                        >
                          Restore
                        </button>
                      ) : (
                        <>
                          <button
                            type="button"
                            className={`btn btn-sm cms-btn ${u.is_active ? "cms-btn-success" : "btn-outline-secondary"}`}
                            onClick={async () => {
                              const patchActive = () =>
                                apiRequest(`/api/admin/users/${u.id}/`, {
                                  method: "PATCH",
                                  body: JSON.stringify({ is_active: !u.is_active }),
                                });
                              try {
                                try {
                                  await patchActive();
                                } catch (e: any) {
                                  if (e?.data?.reauth_required) {
                                    const ok = await promptAndReauthenticate(`${u.is_active ? "deactivate" : "activate"} account ${u.username}`, user.mfa_enabled);
                                    if (!ok) return;
                                    await patchActive();
                                  } else {
                                    throw e;
                                  }
                                }
                                await loadAll();
                              } catch (e: any) {
                                setErr(e.message);
                              }
                            }}
                          >
                            {u.is_active ? "Active" : "Inactive"}
                          </button>
                          <button
                            type="button"
                            className={`btn btn-sm cms-btn ${u.is_suspended ? "cms-btn-danger" : "btn-outline-warning"}`}
                            onClick={async () => {
                              const patchSuspend = () =>
                                apiRequest(`/api/admin/users/${u.id}/`, {
                                  method: "PATCH",
                                  body: JSON.stringify({ is_suspended: !u.is_suspended }),
                                });
                              try {
                                try {
                                  await patchSuspend();
                                } catch (e: any) {
                                  if (e?.data?.reauth_required) {
                                    const ok = await promptAndReauthenticate(`${u.is_suspended ? "unsuspend" : "suspend"} account ${u.username}`, user.mfa_enabled);
                                    if (!ok) return;
                                    await patchSuspend();
                                  } else {
                                    throw e;
                                  }
                                }
                                await loadAll();
                              } catch (e: any) {
                                setErr(e.message);
                              }
                            }}
                          >
                            {u.is_suspended ? "Suspended" : "Suspend"}
                          </button>
                          {u.is_locked && (
                            <button
                              type="button"
                              className="btn btn-sm cms-btn cms-btn-warning"
                              onClick={async () => {
                                const patchUnlock = () =>
                                  apiRequest(`/api/admin/users/${u.id}/`, {
                                    method: "PATCH",
                                    body: JSON.stringify({ unlock: true }),
                                  });
                                try {
                                  try {
                                    await patchUnlock();
                                  } catch (e: any) {
                                    if (e?.data?.reauth_required) {
                                      const ok = await promptAndReauthenticate(`unlock account ${u.username}`, user.mfa_enabled);
                                      if (!ok) return;
                                      await patchUnlock();
                                    } else {
                                      throw e;
                                    }
                                  }
                                  setMsg(`Unlocked ${u.username}.`);
                                  await loadAll();
                                } catch (e: any) {
                                  setErr(e.message);
                                }
                              }}
                            >
                              Unlock
                            </button>
                          )}
                          <button
                            type="button"
                            className="btn btn-sm btn-outline-secondary cms-btn"
                            onClick={async () => {
                              const res = await apiRequest<{ results: any[] }>(`/api/admin/users/${u.id}/history/`);
                              setUserHistory({ user: u, logs: res.results || [] });
                            }}
                          >
                            History
                          </button>
                          {u.id !== user.id && (
                            <button
                              type="button"
                              className="btn btn-sm cms-btn cms-btn-danger"
                              onClick={() => setConfirmDeleteUser(u)}
                            >
                              Delete
                            </button>
                          )}
                        </>
                      )}
                    </div>
                  ),
                },
              ]}
            />
          )}

          {/* 2. Create New User (Middle) */}
          <div className="cms-box mt-3">
            <div className="cms-box-header">
              <span>Create New User</span>
            </div>
            <div className="cms-box-body">
              <form
                className="row g-2"
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (creatingUser) return;
                  setErr("");
                  setMsg("");
                  setCreatingUser(true);
                  try {
                    const cleanId = (newUser.registration_number || newUser.username || "").trim();
                    const payload: Record<string, any> = {
                      ...newUser,
                      registration_number: cleanId,
                      username: cleanId,
                      full_name: newUser.full_name.trim(),
                      department: newUser.department.trim(),
                    };
                    if (newUser.role === "FACULTY") {
                      payload.faculty_permissions = newFacPerms;
                    }
                    const res = await apiRequest<any>("/api/admin/users/", {
                      method: "POST",
                      body: JSON.stringify(payload),
                    });
                    setCreatedAccountNotice({
                      username: res.user.username,
                      role: res.user.role,
                      oneTimePassword: res.one_time_password || undefined,
                    });
                    setMsg(
                      `Created ${res.user.role} account '${res.user.username}'.` +
                        (res.one_time_password ? ` One-time password: ${res.one_time_password}` : "")
                    );
                    setNewUser({
                      username: "",
                      registration_number: "",
                      full_name: "",
                      department: "",
                      email: "",
                      role: "FACULTY",
                      password: "",
                    });
                    setNewFacPerms({
                      can_view_requests: true,
                      can_approve: true,
                      can_reject: true,
                      can_request_info: true,
                      can_generate_certificates: true,
                      can_request_batch_verification: true,
                    });
                    setShowNewUserPassword(false);
                    await loadAll();
                  } catch (ex: any) {
                    setErr(ex.message);
                  } finally {
                    setCreatingUser(false);
                  }
                }}
              >
                <div className="col-md-2">
                  <select className="form-select" value={newUser.role} onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}>
                    <option value="FACULTY">Faculty</option>
                    <option value="ADMIN">Administrator</option>
                  </select>
                </div>
                <div className="col-md-2">
                  <input
                    className="form-control"
                    placeholder="User ID / Staff ID"
                    autoComplete="off"
                    value={newUser.registration_number}
                    onChange={(e) => setNewUser({ ...newUser, registration_number: e.target.value, username: e.target.value })}
                    required
                  />
                </div>
                <div className="col-md-2">
                  <input
                    className="form-control"
                    placeholder="Full Name"
                    autoComplete="off"
                    value={newUser.full_name}
                    onChange={(e) => setNewUser({ ...newUser, full_name: e.target.value })}
                    required
                  />
                </div>
                <div className="col-md-2">
                  <input
                    className="form-control"
                    list="cms-dept-datalist"
                    placeholder="Department"
                    autoComplete="off"
                    value={newUser.department}
                    onChange={(e) => setNewUser({ ...newUser, department: e.target.value })}
                  />
                  <datalist id="cms-dept-datalist">
                    {facets.departments.map((d) => <option key={d} value={d} />)}
                  </datalist>
                </div>
                <div className="col-md-2">
                  <div className="input-group">
                    <input
                      type={showNewUserPassword ? "text" : "password"}
                      className="form-control"
                      placeholder="Password (min 8)"
                      autoComplete="new-password"
                      value={newUser.password}
                      onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                    />
                    <button
                      type="button"
                      className="btn btn-outline-secondary cms-btn"
                      onClick={() => setShowNewUserPassword((v) => !v)}
                      aria-label={showNewUserPassword ? "Hide new user password" : "Show new user password"}
                    >
                      {showNewUserPassword ? "Hide" : "Show"}
                    </button>
                  </div>
                </div>
                <div className="col-md-2">
                  <button type="submit" className="btn cms-btn cms-btn-primary w-100" disabled={creatingUser}>
                    {creatingUser ? "Creating..." : "Create User"}
                  </button>
                </div>
                {newUser.role === "FACULTY" && (
                  <div className="col-12 mt-2">
                    <div className="p-2 border bg-light d-flex flex-wrap gap-3 align-items-center small">
                      <span className="fw-semibold">Initial Faculty Permissions:</span>
                      {(
                        [
                          ["can_view_requests", "View Requests"],
                          ["can_approve", "Approve"],
                          ["can_reject", "Reject"],
                          ["can_generate_certificates", "Generate PDFs"],
                          ["can_request_batch_verification", "Batch Verify"],
                        ] as const
                      ).map(([k, label]) => (
                        <label key={k} className="form-check-label d-inline-flex align-items-center gap-1">
                          <input
                            type="checkbox"
                            className="form-check-input mt-0"
                            checked={Boolean(newFacPerms[k])}
                            onChange={(e) => setNewFacPerms((prev) => ({ ...prev, [k]: e.target.checked }))}
                          />
                          {label}
                        </label>
                      ))}
                    </div>
                  </div>
                )}
              </form>
              {createdAccountNotice && (
                <div className="alert alert-success rounded-0 mt-2 mb-0 py-2 d-flex flex-wrap justify-content-between align-items-center gap-2">
                  <div className="small">
                    <strong>{createdAccountNotice.role} Created:</strong> ID <code>{createdAccountNotice.username}</code>{" "}
                    (sign in at <code>{createdAccountNotice.role === "ADMIN" ? "/admin" : "/faculty"}</code>)
                    {createdAccountNotice.oneTimePassword && (
                      <>
                        {" "}— One-Time Password: <code>{createdAccountNotice.oneTimePassword}</code>
                      </>
                    )}
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-success cms-btn"
                    onClick={() => setCreatedAccountNotice(null)}
                  >
                    Dismiss
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* 3. Faculty & Staff Password Reset Requests (Bottom) */}
          <div className="cms-box mt-3">
            <div className="cms-box-header">
              <span>Faculty & Staff Password Reset Requests</span>
            </div>
            <div className="cms-box-body p-2">
              {resetRequests.length === 0 ? (
                <div className="small text-muted">No password-reset requests.</div>
              ) : (
                <div className="table-responsive">
                  <table className="table table-bordered table-sm mb-0">
                    <thead className="table-light">
                      <tr>
                        <th>Identifier</th>
                        <th>User</th>
                        <th>Role / Dept</th>
                        <th>Status</th>
                        <th>Requested</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {resetRequests.map((pr) => (
                        <tr key={pr.id}>
                          <td>{pr.requested_identifier}</td>
                          <td>{pr.full_name || pr.username || "—"}</td>
                          <td>{pr.role} {pr.department ? `/ ${pr.department}` : ""}</td>
                          <td><strong>{pr.status}</strong></td>
                          <td>{pr.created_at?.slice(0, 16).replace("T", " ")}</td>
                          <td>
                            {pr.status === "PENDING" ? (
                              <div className="d-flex gap-1">
                                <button
                                  type="button"
                                  className="btn btn-sm cms-btn cms-btn-success"
                                  disabled={busyAction}
                                  onClick={async () => {
                                    setBusyAction(true);
                                    setErr("");
                                    try {
                                      let res: { reset_token: string; expires_in_minutes: number };
                                      try {
                                        res = await apiRequest<{ reset_token: string; expires_in_minutes: number }>(
                                          `/api/admin/password-reset-requests/${pr.id}/decision/`,
                                          { method: "POST", body: JSON.stringify({ decision: "approve" }) }
                                        );
                                      } catch (innerErr: any) {
                                        if (innerErr?.data?.reauth_required || innerErr?.status === 403) {
                                          const ok = await promptAndReauthenticate("approve password reset request", user.mfa_enabled);
                                          if (!ok) return;
                                          res = await apiRequest<{ reset_token: string; expires_in_minutes: number }>(
                                            `/api/admin/password-reset-requests/${pr.id}/decision/`,
                                            { method: "POST", body: JSON.stringify({ decision: "approve" }) }
                                          );
                                        } else {
                                          throw innerErr;
                                        }
                                      }
                                      setMsg(`Reset approved. Single-use token (valid ${res.expires_in_minutes} min): ${res.reset_token}`);
                                      await loadAll();
                                    } catch (e: any) {
                                      setErr(e.message);
                                    } finally {
                                      setBusyAction(false);
                                    }
                                  }}
                                >
                                  Approve
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-sm cms-btn cms-btn-danger"
                                  disabled={busyAction}
                                  onClick={async () => {
                                    setBusyAction(true);
                                    setErr("");
                                    try {
                                      try {
                                        await apiRequest(`/api/admin/password-reset-requests/${pr.id}/decision/`, {
                                          method: "POST",
                                          body: JSON.stringify({ decision: "reject", reason: "Rejected by administrator" }),
                                        });
                                      } catch (innerErr: any) {
                                        if (innerErr?.data?.reauth_required || innerErr?.status === 403) {
                                          const ok = await promptAndReauthenticate("reject password reset request", user.mfa_enabled);
                                          if (!ok) return;
                                          await apiRequest(`/api/admin/password-reset-requests/${pr.id}/decision/`, {
                                            method: "POST",
                                            body: JSON.stringify({ decision: "reject", reason: "Rejected by administrator" }),
                                          });
                                        } else {
                                          throw innerErr;
                                        }
                                      }
                                      setMsg("Password reset request rejected.");
                                      await loadAll();
                                    } catch (e: any) {
                                      setErr(e.message);
                                    } finally {
                                      setBusyAction(false);
                                    }
                                  }}
                                >
                                  Reject
                                </button>
                              </div>
                            ) : (
                              <span className="small text-muted">{pr.reviewed_by || pr.status}</span>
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
        </>
      )}

      {activeNav === "excel" && (
        <>
          {connectorData && (
            <div className="cms-box mb-3">
              <div className="cms-box-header">
                <span>Secure Local Excel Connector ({connectorData.config?.last_status || "DISCONNECTED"})</span>
                <button
                  type="button"
                  className="btn btn-sm btn-light cms-btn"
                  disabled={busyAction}
                  onClick={async () => {
                    setBusyAction(true);
                    setErr("");
                    try {
                      const res = await apiRequest<any>("/api/admin/connector/", {
                        method: "POST",
                        body: JSON.stringify({ action: "test" }),
                      });
                      setMsg(res.available ? "Local connector is CONNECTED." : `Connector offline: ${res.error}`);
                      await loadAll();
                    } catch (e: any) {
                      setErr(e.message);
                    } finally {
                      setBusyAction(false);
                    }
                  }}
                >
                  Test Connection
                </button>
              </div>
              <div className="cms-box-body">
                <div className="row g-2 align-items-end mb-3">
                  <div className="col-md-2">
                    <label className="form-check-label small d-flex align-items-center gap-1">
                      <input
                        type="checkbox"
                        checked={!!connectorData.config?.is_enabled}
                        onChange={async (e) => {
                          setErr("");
                          setMsg("");
                          try {
                            await apiRequest("/api/admin/connector/", {
                              method: "PUT",
                              body: JSON.stringify({ is_enabled: e.target.checked }),
                            });
                            await loadAll();
                          } catch (ex: any) {
                            setErr(ex?.message || "Failed to update Local Connector status.");
                            await loadAll().catch(() => {});
                          }
                        }}
                      />
                      Enable Connector
                    </label>
                  </div>
                  <div className="col-md-4">
                    <label className="form-label small mb-1">Connector URL (HTTPS/Local)</label>
                    <input
                      type="text"
                      className="form-control form-control-sm"
                      defaultValue={connectorData.config?.connector_url || ""}
                      onBlur={async (e) => {
                        if (e.target.value === (connectorData.config?.connector_url || "")) return;
                        setErr("");
                        try {
                          await apiRequest("/api/admin/connector/", {
                            method: "PUT",
                            body: JSON.stringify({ connector_url: e.target.value }),
                          });
                          await loadAll();
                        } catch (ex: any) {
                          setErr(ex?.message || "Failed to update Connector URL.");
                        }
                      }}
                    />
                  </div>
                  <div className="col-md-2">
                    <label className="form-label small mb-1">Max Batch Size</label>
                    <input
                      type="number"
                      className="form-control form-control-sm"
                      defaultValue={connectorData.config?.max_batch_size || 500}
                      onBlur={async (e) => {
                        if (Number(e.target.value) === (connectorData.config?.max_batch_size || 500)) return;
                        setErr("");
                        try {
                          await apiRequest("/api/admin/connector/", {
                            method: "PUT",
                            body: JSON.stringify({ max_batch_size: Number(e.target.value) }),
                          });
                          await loadAll();
                        } catch (ex: any) {
                          setErr(ex?.message || "Failed to update Max Batch Size.");
                        }
                      }}
                    />
                  </div>
                  <div className="col-md-4">
                    <label className="form-check-label small d-flex align-items-center gap-1">
                      <input
                        type="checkbox"
                        checked={!!connectorData.config?.require_verification_for_approval}
                        onChange={async (e) => {
                          await apiRequest("/api/admin/connector/", {
                            method: "PUT",
                            body: JSON.stringify({ require_verification_for_approval: e.target.checked }),
                          });
                          await loadAll();
                        }}
                      />
                      Require Verification Before Approval
                    </label>
                  </div>
                </div>

                <div className="d-flex gap-2 align-items-center mb-2" style={{ maxWidth: 460 }}>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    value={newDeviceName}
                    onChange={(e) => setNewDeviceName(e.target.value)}
                    placeholder="Workstation Name"
                  />
                  <button
                    type="button"
                    className="btn btn-sm cms-btn cms-btn-primary"
                    onClick={async () => {
                      const res = await apiRequest<any>("/api/admin/connector/", {
                        method: "POST",
                        body: JSON.stringify({ action: "register_device", name: newDeviceName }),
                      });
                      setMsg(`Registered Device ID: ${res.device.device_id} | Shared Secret (save now): ${res.shared_secret}`);
                      await loadAll();
                    }}
                  >
                    Register Connector Device
                  </button>
                </div>

                {(connectorData.devices || []).length > 0 && (
                  <div className="small mb-2">
                    <strong>Devices:</strong>{" "}
                    {connectorData.devices.map((d: any) => (
                      <span key={d.id} className="me-3">
                        {d.name} (<code>{d.device_id}</code>) [{d.is_active ? "Active" : "Revoked"}]
                        {d.is_active && (
                          <button
                            type="button"
                            className="btn btn-link btn-sm text-danger p-0 ms-1"
                            onClick={async () => {
                              await apiRequest(`/api/admin/connector/devices/${d.id}/`, { method: "DELETE" });
                              await loadAll();
                            }}
                          >
                            Revoke
                          </button>
                        )}
                      </span>
                    ))}
                  </div>
                )}

                {(connectorData.flagged_mismatches || []).length > 0 && (
                  <div className="mt-2">
                    <strong className="small text-danger">Flagged Database Mismatches ({connectorData.flagged_mismatches.length}):</strong>
                    <ul className="small mb-0 ps-3">
                      {connectorData.flagged_mismatches.map((fm: any) => (
                        <li key={fm.id}>
                          <strong>{fm.reference_number}</strong> ({fm.registration_number} - {fm.student_name}): {fm.reason}
                        </li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="cms-box">
            <div className="cms-box-header">
              <span>Upload Encrypted Master Excel Workbook (.xlsx / .xlsm)</span>
              <a className="btn btn-sm btn-light cms-btn" href={withPortalParam("/api/admin/export-records/")}>
                Export Records (.xlsx)
              </a>
            </div>
            <div className="cms-box-body">
              <form className="d-flex gap-2 align-items-center" onSubmit={handleUploadExcel}>
                <input
                  type="file"
                  className="form-control"
                  accept=".xlsx,.xlsm"
                  onChange={(e) => setExcelFile(e.target.files?.[0] || null)}
                  required
                />
                <button type="submit" className="btn cms-btn cms-btn-primary">
                  Upload & Discover Fields
                </button>
              </form>

              {importSummary && (
                <div className="mt-3 p-2 border bg-light">
                  <strong>
                    Import Summary ({importSummary.sheet_name}
                    {importSummary.header_row_number ? ` · Header Row ${importSummary.header_row_number}` : ""}):
                  </strong>{" "}
                  Total: {importSummary.total_rows} | Valid: {importSummary.valid_rows} | Duplicates: {importSummary.duplicate_rows} | Missing Fields: {importSummary.missing_field_rows}
                  {importSummary.auto_mapped_standard_fields && Object.keys(importSummary.auto_mapped_standard_fields).length > 0 && (
                    <div className="mt-1 small text-muted">
                      Detected Core Columns:{" "}
                      <code>
                        {Object.entries(importSummary.auto_mapped_standard_fields)
                          .map(([k, v]) => `${v} → ${k}`)
                          .join(" | ")}
                      </code>
                    </div>
                  )}
                  {importSummary.newly_discovered_fields?.length > 0 && (
                    <div className="mt-1 text-primary">
                      Newly Discovered Custom Fields (restricted to Admin until enabled):{" "}
                      <code>{importSummary.newly_discovered_fields.join(", ")}</code>
                    </div>
                  )}
                  {importSummary.missing_columns_flagged?.length > 0 && (
                    <div className="mt-1 text-danger">
                      Missing Source Columns Detected: {importSummary.missing_columns_flagged.join(", ")}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Dataset Deletion / Purge Impact Confirmation Panel */}
          {workbookImpact && (
            <div className="alert alert-warning rounded-0 border border-danger mb-3">
              <div className="fw-bold mb-1">
                {workbookImpact.permanent
                  ? `Confirm Permanent Purge: ${workbookImpact.wb.original_filename}`
                  : `Confirm Reversible Deletion: ${workbookImpact.wb.original_filename}`}
              </div>
              <div className="small mb-2">
                <div>• <strong>Linked Student Records in Dataset:</strong> {workbookImpact.impact?.record_count ?? 0} ({workbookImpact.impact?.active_record_count ?? 0} currently active)</div>
                <div>• <strong>Protected Records with Existing Applications / Certificates:</strong> {workbookImpact.impact?.referenced_record_count ?? 0} (these will remain safely preserved so existing certificates never break)</div>
                <div>• <strong>Unreferenced Student Rows:</strong> {workbookImpact.impact?.unreferenced_record_count ?? 0}</div>
                {workbookImpact.permanent ? (
                  <div className="text-danger mt-1">
                    Permanent purge deletes the encrypted Excel file and removes unreferenced rows forever. Unrelated datasets and audit history remain untouched.
                  </div>
                ) : (
                  <div className="text-muted mt-1">
                    Soft deletion moves linked records out of active student workflows and preserves the encrypted source workbook so you can restore anytime.
                  </div>
                )}
              </div>
              <div className="row g-2 align-items-end">
                <div className="col-12 col-md-5">
                  <input
                    className="form-control form-control-sm"
                    placeholder="Reason for audit trail (optional)"
                    value={deleteWbReason}
                    onChange={(e) => setDeleteWbReason(e.target.value)}
                  />
                </div>
                {workbookImpact.permanent && (
                  <div className="col-12 col-md-4">
                    <input
                      className="form-control form-control-sm"
                      placeholder="Type PERMANENTLY DELETE"
                      value={purgePhrase}
                      onChange={(e) => setPurgePhrase(e.target.value)}
                    />
                  </div>
                )}
                <div className="col-12 col-md-auto d-flex gap-2">
                  <button
                    type="button"
                    className="btn btn-sm cms-btn cms-btn-danger"
                    disabled={busyAction}
                    onClick={async () => {
                      if (workbookImpact.permanent) {
                        if (purgePhrase !== "PERMANENTLY DELETE") {
                          setErr("Type exact phrase 'PERMANENTLY DELETE' before permanent purge.");
                          return;
                        }
                        try {
                          const ok = await promptAndReauthenticate("permanently purge Excel dataset", user.mfa_enabled);
                          if (!ok) return;
                        } catch (ex: any) {
                          setErr(ex.message);
                          return;
                        }
                      }
                      setBusyAction(true);
                      setErr("");
                      try {
                        const res = await apiRequest<{ detail: string }>(
                          `/api/admin/workbooks/${workbookImpact.wb.id}/${workbookImpact.permanent ? "?permanent=true" : ""}`,
                          {
                            method: "DELETE",
                            body: JSON.stringify({
                              reason: deleteWbReason,
                              confirm_phrase: purgePhrase,
                              permanent: workbookImpact.permanent,
                            }),
                          }
                        );
                        setMsg(res.detail || "Dataset updated.");
                        if (viewingWorkbook?.wb?.id === workbookImpact.wb.id) {
                          setViewingWorkbook(null);
                        }
                        setWorkbookImpact(null);
                        await loadAll();
                      } catch (ex: any) {
                        setErr(ex.message);
                      } finally {
                        setBusyAction(false);
                      }
                    }}
                  >
                    {busyAction
                      ? <CmsInlineSpinner label="Processing..." />
                      : workbookImpact.permanent
                      ? "Confirm Permanent Purge"
                      : "Confirm Soft Delete"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-secondary cms-btn"
                    onClick={() => setWorkbookImpact(null)}
                  >
                    Cancel
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* Lazy-Loaded Secure Master Data Viewer (hidden until "View Records" is clicked) */}
          {viewingWorkbook && (
            <div className="cms-box mb-3">
              <div className="cms-box-header">
                <span>
                  Secure Master Data Viewer — {viewingWorkbook.wb.original_filename} ({viewingWorkbook.total} record{viewingWorkbook.total === 1 ? "" : "s"})
                </span>
                <button
                  type="button"
                  className="btn btn-sm btn-light cms-btn"
                  onClick={() => {
                    setViewingWorkbook(null);
                    setWbSearch("");
                  }}
                >
                  Close Viewer
                </button>
              </div>
              <div className="cms-box-body">
                <form
                  className="d-flex gap-2 mb-2 flex-wrap"
                  onSubmit={(e) => {
                    e.preventDefault();
                    openWorkbookRecords(viewingWorkbook.wb.id, 1, wbSearch);
                  }}
                >
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    style={{ maxWidth: 300 }}
                    placeholder="Search student name, register number, dept..."
                    value={wbSearch}
                    onChange={(e) => setWbSearch(e.target.value)}
                  />
                  <button type="submit" className="btn btn-sm cms-btn cms-btn-primary" disabled={wbRecordsLoading}>
                    {wbRecordsLoading ? <CmsInlineSpinner label="Loading..." /> : "Search Dataset"}
                  </button>
                </form>

                {wbRecordsLoading ? (
                  <CmsSkeletonTable rows={5} cols={5} />
                ) : (
                  <div className="table-responsive">
                    <table className="table table-bordered table-sm mb-2 small">
                      <thead className="table-light">
                        <tr>
                          <th>Row</th>
                          <th>Register No</th>
                          <th>Student Name</th>
                          <th>Department</th>
                          <th>Batch</th>
                          <th>Email</th>
                          <th>Dataset Columns</th>
                          <th>State</th>
                        </tr>
                      </thead>
                      <tbody>
                        {viewingWorkbook.rows.length === 0 ? (
                          <tr>
                            <td colSpan={8} className="text-center text-muted py-3">
                              No imported student rows found for this Excel dataset.
                            </td>
                          </tr>
                        ) : (
                          viewingWorkbook.rows.map((rec: any) => (
                            <tr key={rec.id}>
                              <td>{rec.row_number ?? "—"}</td>
                              <td><code>{rec.registration_number}</code></td>
                              <td>{rec.full_name}</td>
                              <td>{rec.department || "—"}</td>
                              <td>{rec.batch_label || "—"}</td>
                              <td>{rec.email || "—"}</td>
                              <td>
                                {Object.entries(rec.raw_columns || {})
                                  .filter(([k]) => !["Student Name", "Register Number", "Department", "Email"].includes(k))
                                  .slice(0, 4)
                                  .map(([k, v]) => `${k}: ${String(v || "—")}`)
                                  .join(" | ") || "—"}
                              </td>
                              <td>
                                <span className={`cms-badge ${rec.is_archived ? "cms-badge-warn" : "cms-badge-ok"}`}>
                                  {rec.is_archived ? "Archived" : "Active"}
                                </span>
                              </td>
                            </tr>
                          ))
                        )}
                      </tbody>
                    </table>
                  </div>
                )}

                {viewingWorkbook.total > 0 && (
                  <PaginationControls
                    currentPage={viewingWorkbook.page}
                    totalItems={viewingWorkbook.total}
                    pageSize={viewingWorkbook.pageSize}
                    disabled={wbRecordsLoading}
                    onPageChange={(nextPage) => openWorkbookRecords(viewingWorkbook.wb.id, nextPage, wbSearch)}
                  />
                )}
              </div>
            </div>
          )}

          <DataTable
            title="Uploaded Master Excel Datasets (Active)"
            rows={workbooks}
            rowKey={(w) => w.id}
            columns={[
              {
                key: "original_filename",
                header: "Dataset File",
                render: (w) => (
                  <div>
                    <div className="fw-semibold">{w.original_filename}</div>
                    <div className="small text-muted">
                      Sheet: {w.selected_sheet || "—"} · {(w.detected_headers || []).length} column(s)
                    </div>
                  </div>
                ),
              },
              { key: "uploaded_at", header: "Upload Date", render: (w) => w.uploaded_at?.slice(0, 16).replace("T", " ") },
              {
                key: "record_count",
                header: "Records",
                render: (w) => (
                  <span>
                    <strong>{w.record_count ?? w.valid_rows}</strong> linked ({w.total_rows} rows)
                  </span>
                ),
              },
              {
                key: "import_status",
                header: "Import Status",
                render: (w) => (
                  <span className={`cms-badge ${w.import_status === "FAILED" ? "cms-badge-danger" : w.import_status === "PARTIAL" ? "cms-badge-warn" : "cms-badge-ok"}`}>
                    {w.import_status_label || w.import_status || "Imported"}
                  </span>
                ),
              },
              {
                key: "actions",
                header: "Dataset Controls",
                render: (w) => (
                  <div className="d-flex gap-1 flex-wrap">
                    <button
                      type="button"
                      className="btn btn-sm cms-btn cms-btn-primary"
                      onClick={() => {
                        setWbSearch("");
                        openWorkbookRecords(w.id, 1, "");
                      }}
                    >
                      View Records
                    </button>
                    <button
                      type="button"
                      className="btn btn-sm cms-btn cms-btn-danger"
                      onClick={() => promptWorkbookDelete(w, false)}
                    >
                      Delete Dataset
                    </button>
                  </div>
                ),
              },
            ]}
          />

          {deletedWorkbooks.length > 0 && (
            <DataTable
              title="Soft-Deleted Excel Datasets (Recoverable)"
              rows={deletedWorkbooks}
              rowKey={(w) => w.id}
              columns={[
                { key: "original_filename", header: "Deleted Dataset", render: (w) => w.original_filename },
                { key: "deleted_at", header: "Deleted Date", render: (w) => w.deleted_at?.slice(0, 16).replace("T", " ") || "—" },
                { key: "record_count", header: "Linked Records", render: (w) => w.record_count ?? 0 },
                { key: "delete_reason", header: "Reason", render: (w) => w.delete_reason || "—" },
                {
                  key: "actions",
                  header: "Recovery / Purge",
                  render: (w) => (
                    <div className="d-flex gap-1 flex-wrap">
                      <button
                        type="button"
                        className="btn btn-sm cms-btn cms-btn-success"
                        disabled={busyAction}
                        onClick={async () => {
                          setBusyAction(true);
                          setErr("");
                          try {
                            const res = await apiRequest<{ detail: string }>(`/api/admin/workbooks/${w.id}/restore/`, { method: "POST" });
                            setMsg(res.detail || `Restored ${w.original_filename}.`);
                            await loadAll();
                          } catch (ex: any) {
                            setErr(ex.message);
                          } finally {
                            setBusyAction(false);
                          }
                        }}
                      >
                        Restore
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm cms-btn cms-btn-primary"
                        onClick={() => {
                          setWbSearch("");
                          openWorkbookRecords(w.id, 1, "");
                        }}
                      >
                        View Records
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm btn-outline-danger cms-btn"
                        onClick={() => promptWorkbookDelete(w, true)}
                      >
                        Permanent Purge
                      </button>
                    </div>
                  ),
                },
              ]}
            />
          )}

          <div className="d-flex justify-content-end mt-2">
            <button type="button" className="btn btn-sm cms-btn cms-btn-primary" onClick={() => setActiveNav("retention")}>
              Manage Master Record Archival, Retention Policy & Batch Deletion →
            </button>
          </div>
        </>
      )}

      {activeNav === "retention" && (
        <MasterLifecyclePanel mfaEnabled={user.mfa_enabled} onPortalConfigUpdated={() => loadAll()} />
      )}

      {activeNav === "fields" && (
        <>
          <div className="cms-box">
            <div className="cms-box-header">
              <span>Add Custom Certificate Field</span>
            </div>
            <div className="cms-box-body">
              <form
                className="row g-2"
                onSubmit={async (e) => {
                  e.preventDefault();
                  setErr("");
                  setMsg("");
                  try {
                    await apiRequest("/api/admin/fields/", {
                      method: "POST",
                      body: JSON.stringify(newField),
                    });
                    setNewField({ key: "", label: "", category_id: "", data_type: "text", source_column: "" });
                    setMsg("Custom field added.");
                    await loadAll();
                  } catch (ex: any) {
                    setErr(ex?.message || "Failed to create custom field.");
                  }
                }}
              >
                <div className="col-md-2">
                  <input className="form-control" placeholder="KEY (e.g. PROJECT_TITLE)" value={newField.key} onChange={(e) => setNewField({ ...newField, key: e.target.value })} required />
                </div>
                <div className="col-md-2">
                  <input className="form-control" placeholder="Label" value={newField.label} onChange={(e) => setNewField({ ...newField, label: e.target.value })} required />
                </div>
                <div className="col-md-2">
                  <select className="form-select" value={newField.category_id} onChange={(e) => setNewField({ ...newField, category_id: e.target.value })}>
                    <option value="">Custom Fields</option>
                    {categories.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                  </select>
                </div>
                <div className="col-md-2">
                  <select className="form-select" value={newField.data_type} onChange={(e) => setNewField({ ...newField, data_type: e.target.value })}>
                    <option value="text">Text</option>
                    <option value="number">Number</option>
                    <option value="date">Date</option>
                    <option value="boolean">Yes/No</option>
                    <option value="currency">Currency</option>
                    <option value="email">Email</option>
                  </select>
                </div>
                <div className="col-md-2">
                  <input className="form-control" placeholder="Excel Column" value={newField.source_column} onChange={(e) => setNewField({ ...newField, source_column: e.target.value })} />
                </div>
                <div className="col-md-2">
                  <button type="submit" className="btn cms-btn cms-btn-primary w-100">Add Field</button>
                </div>
              </form>
            </div>
          </div>

          <DataTable
            title="Certificate Fields Registry"
            rows={fields}
            rowKey={(f) => f.id}
            columns={[
              { key: "key", header: "Placeholder", render: (f) => <code>{`{{${f.key}}}`}</code> },
              { key: "label", header: "Label", render: (f) => f.label },
              { key: "category_name", header: "Category", render: (f) => f.category_name },
              {
                key: "source_column",
                header: "Excel Column",
                render: (f) => (
                  <span>
                    {f.source_column || "-"}
                    {f.is_column_missing && <span className="badge bg-danger ms-1 rounded-0">Missing</span>}
                  </span>
                ),
              },
              { key: "data_type", header: "Type", render: (f) => f.data_type },
              {
                key: "field_status",
                header: "Access & Status",
                render: (f) => (
                  <div className="d-flex flex-wrap gap-1 align-items-center">
                    <button
                      type="button"
                      className={`btn btn-sm cms-btn ${f.is_enabled ? "cms-btn-success" : "btn-outline-secondary"}`}
                      onClick={() => toggleFieldBool(f, "is_enabled")}
                    >
                      {f.is_enabled ? "Enabled" : "Disabled"}
                    </button>
                    <button
                      type="button"
                      className={`btn btn-sm cms-btn ${f.visible_to_student ? "btn-outline-primary" : "btn-outline-secondary"}`}
                      onClick={() => toggleFieldBool(f, "visible_to_student")}
                      title="Toggle whether Students can view this field"
                    >
                      Student: {f.visible_to_student ? "Shown" : "Hidden"}
                    </button>
                    <button
                      type="button"
                      className={`btn btn-sm cms-btn ${f.visible_to_faculty ? "btn-outline-primary" : "btn-outline-secondary"}`}
                      onClick={() => toggleFieldBool(f, "visible_to_faculty")}
                      title="Toggle whether Faculty can view this field"
                    >
                      Faculty: {f.visible_to_faculty ? "Shown" : "Hidden"}
                    </button>
                    {!f.is_system_standard && (
                      <button
                        type="button"
                        className="btn btn-sm btn-outline-danger cms-btn"
                        onClick={async () => {
                          if (!window.confirm(`Delete custom field '${f.label}'?`)) return;
                          await apiRequest(`/api/admin/fields/${f.id}/`, { method: "DELETE" });
                          await loadAll();
                        }}
                      >
                        Delete
                      </button>
                    )}
                  </div>
                ),
              },
            ]}
          />
        </>
      )}

      {activeNav === "types" && (
        <div className="row g-3">
          <div className="col-12 col-lg-5">
            <div className="cms-box">
              <div className="cms-box-header"><span>Create Event</span></div>
              <div className="cms-box-body">
                <form className="row g-2" onSubmit={async (e) => {
                  e.preventDefault();
                  await apiRequest("/api/admin/events/", { method: "POST", body: JSON.stringify({ name: newEventName, department: newEventDept }) });
                  setNewEventName("");
                  setNewEventDept("");
                  await loadAll();
                }}>
                  <div className="col-6">
                    <input className="form-control" placeholder="Event Name" value={newEventName} onChange={(e) => setNewEventName(e.target.value)} required />
                  </div>
                  <div className="col-4">
                    <input className="form-control" list="cms-dept-datalist-events" placeholder="Department (optional)" value={newEventDept} onChange={(e) => setNewEventDept(e.target.value)} />
                    <datalist id="cms-dept-datalist-events">
                      {facets.departments.map((d) => <option key={d} value={d} />)}
                    </datalist>
                  </div>
                  <div className="col-2">
                    <button type="submit" className="btn cms-btn cms-btn-primary w-100">Create</button>
                  </div>
                </form>
              </div>
            </div>

            <div className="cms-box">
              <div className="cms-box-header"><span>Create Certificate Type</span></div>
              <div className="cms-box-body">
                <form onSubmit={async (e) => {
                  e.preventDefault();
                  await apiRequest("/api/admin/certificate-types/", {
                    method: "POST",
                    body: JSON.stringify({
                      name: newTypeName,
                      event_id: newTypeEventId || null,
                      template_id: newTypeTemplateId || null,
                      numbering_config_json: {
                        prefix: numPrefix,
                        department_code: numDept,
                        event_code: numCode,
                        year: numYear,
                        starting_number: 1,
                        digits: 3,
                        format_pattern: "{prefix}/{department}/{event_code}/{year} {serial}",
                        spaced_digits: numSpaced,
                        underline_serial: true,
                      },
                    }),
                  });
                  setNewTypeName("");
                  await loadAll();
                }}>
                  <input className="form-control mb-2" placeholder="Certificate Type Name" value={newTypeName} onChange={(e) => setNewTypeName(e.target.value)} required />
                  <select className="form-select mb-2" value={newTypeEventId} onChange={(e) => setNewTypeEventId(e.target.value)}>
                    <option value="">-- Link Event --</option>
                    {events.map((ev) => <option key={ev.id} value={ev.id}>{ev.name}</option>)}
                  </select>
                  <select className="form-select mb-2" value={newTypeTemplateId} onChange={(e) => setNewTypeTemplateId(e.target.value)}>
                    <option value="">-- Link PDF Template --</option>
                    {templates.map((t) => <option key={t.id} value={t.id}>{t.name}</option>)}
                  </select>
                  <div className="row g-1 mb-2">
                    <div className="col-3"><input className="form-control form-control-sm" value={numPrefix} onChange={(e) => setNumPrefix(e.target.value)} placeholder="Prefix" /></div>
                    <div className="col-3"><input className="form-control form-control-sm" value={numDept} onChange={(e) => setNumDept(e.target.value)} placeholder="Dept" /></div>
                    <div className="col-3"><input className="form-control form-control-sm" value={numCode} onChange={(e) => setNumCode(e.target.value)} placeholder="Code" /></div>
                    <div className="col-3"><input className="form-control form-control-sm" value={numYear} onChange={(e) => setNumYear(e.target.value)} placeholder="Year" /></div>
                  </div>
                  <label className="form-check-label d-block mb-2">
                    <input type="checkbox" className="form-check-input me-1" checked={numSpaced} onChange={(e) => setNumSpaced(e.target.checked)} />
                    Space & underline digits individually
                  </label>
                  <button type="submit" className="btn cms-btn cms-btn-primary">Save Certificate Type</button>
                </form>
              </div>
            </div>

            <QuestionBuilderPanel certTypes={certTypes} templates={templates} onSaved={loadAll} />
          </div>

          <div className="col-12 col-lg-7">
            <DataTable
              title="Configured Certificate Types"
              rows={certTypes}
              rowKey={(ct) => ct.id}
              columns={[
                { key: "name", header: "Certificate Type", render: (ct) => ct.name },
                { key: "event_name", header: "Event", render: (ct) => ct.event_name || "-" },
                {
                  key: "template_name",
                  header: "Template",
                  render: (ct) => (
                    <select
                      className="form-select form-select-sm"
                      style={{ minWidth: 150 }}
                      value={ct.template_id || ""}
                      onChange={async (e) => {
                        setErr("");
                        try {
                          await apiRequest(`/api/admin/certificate-types/${ct.id}/`, {
                            method: "PATCH",
                            body: JSON.stringify({ template_id: e.target.value || null }),
                          });
                          setMsg(`Updated template for '${ct.name}'.`);
                          await loadAll();
                        } catch (ex: any) {
                          setErr(ex.message);
                        }
                      }}
                    >
                      <option value="">Unassigned</option>
                      {templates.map((t) => (
                        <option key={t.id} value={t.id}>
                          {t.name} {t.file_available === false ? "(File Missing)" : "(Ready)"}
                        </option>
                      ))}
                    </select>
                  ),
                },
                { key: "is_enabled", header: "Status", render: (ct) => (ct.is_enabled ? "Enabled" : "Disabled") },
                {
                  key: "workflow",
                  header: "Approval & Generation Workflow",
                  render: (ct) => (
                    <div className="d-flex gap-1 flex-wrap">
                      {(
                        [
                          ["require_faculty_approval", "Faculty Req"],
                          ["require_admin_approval", "Admin Req"],
                          ["allow_direct_admin_approval", "Direct Admin"],
                          ["faculty_can_generate", "Faculty Gen"],
                        ] as const
                      ).map(([prop, lbl]) => (
                        <button
                          key={prop}
                          type="button"
                          className={`btn btn-sm cms-btn ${ct[prop] ? "cms-btn-success" : "btn-outline-secondary"}`}
                          onClick={async () => {
                            await apiRequest(`/api/admin/certificate-types/${ct.id}/`, {
                              method: "PATCH",
                              body: JSON.stringify({ [prop]: !ct[prop] }),
                            });
                            await loadAll();
                          }}
                        >
                          {lbl}
                        </button>
                      ))}
                    </div>
                  ),
                },
              ]}
            />
          </div>
        </div>
      )}

      {activeNav === "templates" && (
        <>
          <div className="cms-box">
            <div className="cms-box-header"><span>Upload PDF Certificate Template</span></div>
            <div className="cms-box-body">
              <form className="d-flex gap-2" onSubmit={async (e) => {
                e.preventDefault();
                if (!tplFile) return;
                const fd = new FormData();
                fd.append("file", tplFile);
                await apiRequest("/api/admin/templates/", { method: "POST", body: fd });
                setTplFile(null);
                await loadAll();
              }}>
                <input type="file" className="form-control" accept=".pdf" onChange={(e) => setTplFile(e.target.files?.[0] || null)} required />
                <button type="submit" className="btn cms-btn cms-btn-primary">Upload & Detect Placeholders</button>
              </form>
            </div>
          </div>

          <DataTable
            title="PDF Templates & Detected Placeholders"
            rows={templates}
            rowKey={(t) => t.id}
            columns={[
              { key: "name", header: "Template Name", render: (t) => t.name },
              { key: "original_filename", header: "File", render: (t) => t.original_filename },
              {
                key: "placeholders",
                header: "Detected Placeholders",
                render: (t) => t.placeholders_json?.map((p: any) => `{{${p.key}}}`).join(", ") || "None",
              },
              {
                key: "warnings",
                header: "Status / Notes",
                render: (t) => (
                  <span>
                    {t.file_available === false && (
                      <span className="badge bg-danger rounded-0 me-1">File Missing — Re-upload PDF</span>
                    )}
                    {t.detection_warnings?.join(" ") || (t.file_available === false ? "" : "Ready")}
                  </span>
                ),
              },
              {
                key: "action",
                header: "Action",
                render: (t) => (
                  <div className="d-flex gap-1 flex-wrap align-items-center">
                    <button
                      type="button"
                      className="btn btn-sm cms-btn cms-btn-primary"
                      onClick={() => {
                        setEditingTpl(JSON.parse(JSON.stringify(t)));
                        setPreviewResult(null);
                      }}
                    >
                      Configure & Preview
                    </button>
                    <label className="btn btn-sm btn-outline-secondary cms-btn mb-0" style={{ cursor: "pointer" }}>
                      Re-upload PDF
                      <input
                        type="file"
                        accept=".pdf"
                        hidden
                        onChange={async (e) => {
                          const f = e.target.files?.[0];
                          if (!f) return;
                          setErr("");
                          setMsg("");
                          try {
                            const fd = new FormData();
                            fd.append("file", f);
                            await apiRequest(`/api/admin/templates/${t.id}/`, { method: "POST", body: fd });
                            setMsg(`Re-uploaded PDF for template '${t.name}'.`);
                            await loadAll();
                          } catch (ex: any) {
                            setErr(ex.message);
                          }
                        }}
                      />
                    </label>
                    <button
                      type="button"
                      className="btn btn-sm cms-btn cms-btn-danger"
                      onClick={async () => {
                        setErr("");
                        setMsg("");
                        try {
                          await apiRequest(`/api/admin/templates/${t.id}/`, { method: "DELETE" });
                          if (editingTpl?.id === t.id) setEditingTpl(null);
                          setMsg(`Deleted template '${t.name}'.`);
                          await loadAll();
                        } catch (ex: any) {
                          setErr(ex.message);
                        }
                      }}
                    >
                      Delete
                    </button>
                  </div>
                ),
              },
            ]}
          />

          {editingTpl && (
            <div className="cms-box">
              <div className="cms-box-header">
                <span>Template Formatting & Live PDF Preview: {editingTpl.name}</span>
                <button type="button" className="btn btn-sm btn-light cms-btn" onClick={() => setEditingTpl(null)}>
                  Close
                </button>
              </div>
              <div className="cms-box-body">
                <div className="mb-2 d-flex gap-2 flex-wrap">
                  <button
                    type="button"
                    className="btn btn-sm cms-btn btn-outline-primary"
                    onClick={async () => {
                      setErr("");
                      try {
                        const res = await apiRequest<{ results: any[] }>("/api/admin/master-records/?status=active&page_size=1");
                        const first = (res.results || [])[0];
                        if (!first) {
                          setErr("No active Master Data student record found. Import a Master Workbook first or type custom test values below.");
                          return;
                        }
                        const yr = String(first.graduation_year || new Date().getFullYear());
                        setPreviewValues({
                          ...previewValues,
                          STUDENT_NAME: first.full_name || "",
                          REGISTER_NUMBER: first.registration_number || "",
                          DEPARTMENT: first.department || "",
                          BATCH: first.batch_label || "",
                          GRADUATION_YEAR: yr,
                          CERTIFICATE_NUMBER: `${portalConfig.institution_code || "INST"}/${first.department || portalConfig.default_department_code || "GEN"}/${yr} 001`,
                        });
                      } catch (ex: any) {
                        setErr(ex?.message || "Failed to load Master Data sample.");
                      }
                    }}
                  >
                    Load From Live Master Record
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm cms-btn btn-outline-secondary"
                    onClick={() => setPreviewValues({ ...previewValues, STUDENT_NAME: "Li Wei", REGISTER_NUMBER: "REG001" })}
                  >
                    Short Layout Stress
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm cms-btn btn-outline-secondary"
                    onClick={() => setPreviewValues({ ...previewValues, STUDENT_NAME: "Thiruvengadam Balasubramanian Venkataramananathan — José" })}
                  >
                    Long Name Stress
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm cms-btn btn-outline-secondary"
                    onClick={() => setPreviewValues({ ...previewValues, REGISTER_NUMBER: "UNIV-2026-EXTENDED-900001-HONOURS" })}
                  >
                    Long Reg ID Stress
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm cms-btn btn-outline-secondary"
                    onClick={() =>
                      setPreviewValues({
                        ...previewValues,
                        DEPARTMENT: "Department of Mechanical and Automation Engineering",
                        COURSE_NAME: "Industrial Automation, Robotics & Intelligent Control Systems",
                      })
                    }
                  >
                    Long Dept / Course Stress
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm cms-btn cms-btn-primary"
                    onClick={async () => {
                      setErr("");
                      try {
                        const res = await apiRequest<any>(`/api/admin/templates/${editingTpl.id}/preview/`, {
                          method: "POST",
                          body: JSON.stringify({
                            placeholders_json: editingTpl.placeholders_json,
                            values: previewValues,
                          }),
                        });
                        setPreviewResult(res);
                      } catch (e: any) {
                        setErr(e.message || "Preview failed.");
                      }
                    }}
                  >
                    Render Live PDF Preview
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm cms-btn cms-btn-success"
                    onClick={async () => {
                      setErr("");
                      try {
                        await apiRequest(`/api/admin/templates/${editingTpl.id}/`, {
                          method: "PATCH",
                          body: JSON.stringify({ placeholders_json: editingTpl.placeholders_json }),
                        });
                        setMsg("Saved template placeholder configuration.");
                        await loadAll();
                      } catch (e: any) {
                        setErr(e.message || "Failed to save formatting.");
                      }
                    }}
                  >
                    Save Formatting
                  </button>
                  <div className="d-inline-flex gap-1 align-items-center">
                    <input
                      type="text"
                      className="form-control form-control-sm"
                      style={{ width: 170 }}
                      placeholder="New field key (e.g. GRADE)"
                      aria-label="New placeholder field key"
                      value={newPlaceholderKey}
                      onChange={(e) => setNewPlaceholderKey(e.target.value)}
                    />
                    <button
                      type="button"
                      className="btn btn-sm cms-btn btn-outline-primary"
                      onClick={() => {
                        const nextKey = newPlaceholderKey
                          .replace(/[{}]/g, "")
                          .trim()
                          .toUpperCase()
                          .replace(/[^A-Z0-9_]+/g, "_")
                          .replace(/^_+|_+$/g, "");
                        if (!nextKey) return;
                        const next = [
                          ...(editingTpl.placeholders_json || []),
                          {
                            rule_id: `custom-${Date.now()}`,
                            key: nextKey,
                            page_number: 0,
                            x0: 140,
                            y0: 240,
                            x1: 540,
                            y1: 276,
                            baseline_y: 268,
                            available_width: 400,
                            available_height: 36,
                            font_family: "Times New Roman",
                            font_size: 20,
                            min_font_size: 8,
                            max_font_size: 36,
                            bold: false,
                            italic: false,
                            underline: false,
                            multiline: false,
                            color_hex: "#111827",
                            align: "center",
                            vertical_align: "baseline",
                          },
                        ];
                        setEditingTpl({ ...editingTpl, placeholders_json: next });
                        setNewPlaceholderKey("");
                      }}
                    >
                      + Add Field Region
                    </button>
                  </div>
                </div>

                <div className="row g-3">
                  <div className="col-md-6 table-responsive">
                    <table className="cms-data-table">
                      <thead>
                        <tr>
                          <th>Field</th>
                          <th>Font / Size / Min / Color</th>
                          <th>Coords (X / Y / Width)</th>
                          <th>Align / Style</th>
                        </tr>
                      </thead>
                      <tbody>
                        {(editingTpl.placeholders_json || []).map((p: any, idx: number) => (
                          <tr key={p.rule_id || idx}>
                            <td>
                              <code>{`{{${p.key}}}`}</code>
                              <input
                                className="form-control form-control-sm mt-1"
                                placeholder="Sample value"
                                value={previewValues[p.key] || ""}
                                onChange={(e) => setPreviewValues({ ...previewValues, [p.key]: e.target.value })}
                              />
                            </td>
                            <td>
                              <input
                                className="form-control form-control-sm mb-1"
                                value={p.font_family || "Times New Roman"}
                                onChange={(e) => {
                                  const next = [...editingTpl.placeholders_json];
                                  next[idx] = { ...p, font_family: e.target.value };
                                  setEditingTpl({ ...editingTpl, placeholders_json: next });
                                }}
                              />
                              <div className="d-flex gap-1 align-items-center">
                                <input
                                  type="number"
                                  title="Font size (pt)"
                                  className="form-control form-control-sm"
                                  style={{ minWidth: 56 }}
                                  value={p.font_size || 24}
                                  onChange={(e) => {
                                    const next = [...editingTpl.placeholders_json];
                                    next[idx] = { ...p, font_size: Number(e.target.value) };
                                    setEditingTpl({ ...editingTpl, placeholders_json: next });
                                  }}
                                />
                                <input
                                  type="number"
                                  title="Min font size (pt)"
                                  className="form-control form-control-sm"
                                  style={{ minWidth: 56 }}
                                  value={p.min_font_size || 8}
                                  onChange={(e) => {
                                    const next = [...editingTpl.placeholders_json];
                                    next[idx] = { ...p, min_font_size: Number(e.target.value) };
                                    setEditingTpl({ ...editingTpl, placeholders_json: next });
                                  }}
                                />
                                <input
                                  type="color"
                                  title="Text color"
                                  className="form-control form-control-color form-control-sm"
                                  value={p.color_hex || "#111827"}
                                  onChange={(e) => {
                                    const next = [...editingTpl.placeholders_json];
                                    next[idx] = { ...p, color_hex: e.target.value };
                                    setEditingTpl({ ...editingTpl, placeholders_json: next });
                                  }}
                                />
                              </div>
                            </td>
                            <td>
                              <div className="d-flex flex-column gap-1">
                                <div className="d-flex gap-1">
                                  <input
                                    type="number"
                                    title="X0 (pt)"
                                    className="form-control form-control-sm"
                                    style={{ minWidth: 58 }}
                                    value={p.x0 ?? 100}
                                    onChange={(e) => {
                                      const nx0 = Number(e.target.value);
                                      const next = [...editingTpl.placeholders_json];
                                      next[idx] = { ...p, x0: nx0, x1: nx0 + Number(p.available_width || 240) };
                                      setEditingTpl({ ...editingTpl, placeholders_json: next });
                                    }}
                                  />
                                  <input
                                    type="number"
                                    title="Baseline Y (pt)"
                                    className="form-control form-control-sm"
                                    style={{ minWidth: 58 }}
                                    value={p.baseline_y ?? 200}
                                    onChange={(e) => {
                                      const next = [...editingTpl.placeholders_json];
                                      next[idx] = { ...p, baseline_y: Number(e.target.value) };
                                      setEditingTpl({ ...editingTpl, placeholders_json: next });
                                    }}
                                  />
                                </div>
                                <input
                                  type="number"
                                  title="Max Width (pt)"
                                  className="form-control form-control-sm"
                                  value={p.available_width || 240}
                                  onChange={(e) => {
                                    const next = [...editingTpl.placeholders_json];
                                    next[idx] = { ...p, available_width: Number(e.target.value) };
                                    setEditingTpl({ ...editingTpl, placeholders_json: next });
                                  }}
                                />
                              </div>
                            </td>
                            <td>
                              <div className="d-flex gap-1 mb-1">
                                <select
                                  className="form-select form-select-sm"
                                  value={p.align || "center"}
                                  onChange={(e) => {
                                    const next = [...editingTpl.placeholders_json];
                                    next[idx] = { ...p, align: e.target.value };
                                    setEditingTpl({ ...editingTpl, placeholders_json: next });
                                  }}
                                >
                                  <option value="left">Left</option>
                                  <option value="center">Center</option>
                                  <option value="right">Right</option>
                                </select>
                                <select
                                  className="form-select form-select-sm"
                                  title="Vertical Alignment"
                                  value={p.vertical_align || "baseline"}
                                  onChange={(e) => {
                                    const next = [...editingTpl.placeholders_json];
                                    next[idx] = { ...p, vertical_align: e.target.value };
                                    setEditingTpl({ ...editingTpl, placeholders_json: next });
                                  }}
                                >
                                  <option value="baseline">Baseline</option>
                                  <option value="middle">Middle</option>
                                  <option value="top">Top</option>
                                </select>
                              </div>
                              <div className="d-flex gap-2 small flex-wrap">
                                <label>
                                  <input
                                    type="checkbox"
                                    checked={!!p.bold}
                                    onChange={(e) => {
                                      const next = [...editingTpl.placeholders_json];
                                      next[idx] = { ...p, bold: e.target.checked };
                                      setEditingTpl({ ...editingTpl, placeholders_json: next });
                                    }}
                                  />{" "}
                                  B
                                </label>
                                <label>
                                  <input
                                    type="checkbox"
                                    checked={!!p.italic}
                                    onChange={(e) => {
                                      const next = [...editingTpl.placeholders_json];
                                      next[idx] = { ...p, italic: e.target.checked };
                                      setEditingTpl({ ...editingTpl, placeholders_json: next });
                                    }}
                                  />{" "}
                                  I
                                </label>
                                <label>
                                  <input
                                    type="checkbox"
                                    checked={!!p.underline}
                                    onChange={(e) => {
                                      const next = [...editingTpl.placeholders_json];
                                      next[idx] = { ...p, underline: e.target.checked };
                                      setEditingTpl({ ...editingTpl, placeholders_json: next });
                                    }}
                                  />{" "}
                                  U
                                </label>
                                <label>
                                  <input
                                    type="checkbox"
                                    checked={!!p.multiline}
                                    onChange={(e) => {
                                      const next = [...editingTpl.placeholders_json];
                                      next[idx] = { ...p, multiline: e.target.checked };
                                      setEditingTpl({ ...editingTpl, placeholders_json: next });
                                    }}
                                  />{" "}
                                  Wrap
                                </label>
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  <div className="col-md-6">
                    {previewResult ? (
                      <>
                        {previewResult.overflow_errors?.length > 0 && (
                          <div className="alert alert-danger rounded-0 py-2">
                            {previewResult.overflow_errors.join(" ")}
                          </div>
                        )}
                        {previewResult.overlap_warnings?.length > 0 && (
                          <div className="alert alert-warning rounded-0 py-2">
                            <strong>Overlap Detected:</strong> {previewResult.overlap_warnings.join(" ")}
                          </div>
                        )}
                        {previewResult.font_substitutions?.length > 0 && (
                          <div className="alert alert-info rounded-0 py-1 small">
                            <strong>Font Substitute Used:</strong>{" "}
                            {previewResult.font_substitutions.map((s: any) => `${s.key}: ${s.requested} -> ${s.actual}`).join("; ")}
                          </div>
                        )}
                        <div className="small mb-2 text-muted d-flex flex-wrap gap-2 justify-content-between">
                          <span>
                            Fitted Sizes:{" "}
                            {Object.entries(previewResult.chosen_font_sizes || {})
                              .map(([k, v]) => `${k}: ${v}pt`)
                              .join(" | ")}
                          </span>
                          <span className={`badge ${previewResult.fixed_elements_preserved !== false ? "bg-success" : "bg-danger"}`}>
                            {previewResult.fixed_elements_preserved !== false ? "Template Fixed Graphics Intact" : "Graphics Mismatch"}
                          </span>
                        </div>
                        <div className="row g-2">
                          {previewResult.original_png_base64 && (
                            <div className="col-12 col-xl-6">
                              <div className="small fw-semibold mb-1">Original Uploaded Template</div>
                              <img
                                src={`data:image/png;base64,${previewResult.original_png_base64}`}
                                alt="Original Template"
                                className="img-fluid border"
                              />
                            </div>
                          )}
                          <div className={previewResult.original_png_base64 ? "col-12 col-xl-6" : "col-12"}>
                            <div className="small fw-semibold mb-1">Generated Output Preview</div>
                            <img
                              src={`data:image/png;base64,${previewResult.preview_png_base64}`}
                              alt="Live Certificate Preview"
                              className="img-fluid border"
                            />
                          </div>
                        </div>
                      </>
                    ) : (
                      <div className="p-4 border text-center text-muted bg-light">
                        Select a preset or edit values and click <strong>Render Live PDF Preview</strong>.
                      </div>
                    )}
                  </div>
                </div>
              </div>
            </div>
          )}
        </>
      )}

      {activeNav === "audit" && (
        <>
          <div className="cms-box mb-3">
            <div className="cms-box-header">
              <span>Security &amp; Key Management Controls</span>
            </div>
            <div className="cms-box-body d-flex gap-2 flex-wrap">
              <button
                type="button"
                className="btn cms-btn cms-btn-primary"
                onClick={async () => {
                  setErr("");
                  try {
                    const res = await apiRequest<any>("/api/admin/audit-logs/verify/");
                    setMsg(`Audit Chain: ${res.message} (${res.checked_entries} entries verified)`);
                  } catch (e: any) {
                    setErr(e?.message || "Failed to verify audit log integrity.");
                  }
                }}
              >
                Verify Audit Hash Chain
              </button>
              <button
                type="button"
                className="btn cms-btn cms-btn-warning"
                onClick={async () => {
                  try {
                    const ok = await promptAndReauthenticate("rotate encryption keys", user.mfa_enabled);
                    if (!ok) return;
                    const res = await apiRequest<any>("/api/admin/security/rotate-keys/", { method: "POST" });
                    setMsg(`Keys rotated to v${res.active_key_version} (Workbooks: ${res.rotated_workbooks}, Certs: ${res.rotated_certificates})`);
                  } catch (e: any) {
                    setErr(e?.message || "Key rotation failed.");
                  }
                }}
              >
                Rotate Encryption Keys
              </button>
              <button
                type="button"
                className="btn cms-btn btn-outline-danger"
                onClick={() => setActiveNav("retention")}
              >
                Server Erase Switch &amp; Retention →
              </button>
            </div>
          </div>

          <ServerBackupManager mfaEnabled={user.mfa_enabled} onMessage={setMsg} onError={setErr} />

          <DataTable<any>
            title="System Audit Logs"
            rows={auditLogs}
            rowKey={(a) => a.id}
            columns={[
              { key: "sequence_num", header: "#", render: (a) => a.sequence_num },
              { key: "timestamp", header: "Timestamp", render: (a) => a.timestamp?.slice(0, 19).replace("T", " ") },
              { key: "actor_identifier", header: "Actor", render: (a) => `${a.actor_identifier || "-"} (${a.actor_role || "-"})` },
              { key: "action", header: "Action", render: (a) => a.action },
              { key: "entry_hash", header: "Hash", render: (a) => <code>{a.entry_hash}</code> },
              { key: "success", header: "Status", render: (a) => (a.success ? "Success" : "Failed") },
            ]}
          />
        </>
      )}

      {activeNav === "security" && (
        <AccountSecurityPanel
          user={user}
          onUserUpdated={onUserUpdated}
          onMessage={(m) => {
            setErr("");
            setMsg(m);
          }}
          onError={(e) => {
            setMsg("");
            setErr(e);
          }}
        />
      )}

      {activeNav === "server-ops" && <ServerOpsPanel />}
    </PortalShell>
  );
};
