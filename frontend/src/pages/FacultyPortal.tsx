import React, { useCallback, useState } from "react";
import { apiRequest, PortalUser, withPortalParam } from "../api/client";
import { AccountSecurityPanel } from "../components/AccountSecurityPanel";
import { ColumnDef, DataTable } from "../components/DataTable";
import { InspectionComparisonPanel } from "../components/InspectionComparisonPanel";
import { NavItem, PortalShell } from "../components/PortalShell";
import { CmsInlineSpinner, CmsProgressBar, CmsSkeletonTable, CmsTopProgress } from "../components/CmsLoader";
import { usePortalSync } from "../hooks/usePortalSync";

interface FacultyPortalProps {
  user: PortalUser;
  onLogout: () => void;
  onUserUpdated: (user: PortalUser) => void;
}

const FACULTY_NAV: NavItem[] = [
  { key: "dashboard", label: "Dashboard", icon: "◔" },
  { key: "requests", label: "Incoming Requests", icon: "☰" },
  { key: "verify", label: "Record Verification", icon: "⇄" },
  { key: "approved", label: "Approved & Generation", icon: "✓" },
  { key: "security", label: "Account & Password", icon: "⚑" },
];

export const FacultyPortal: React.FC<FacultyPortalProps> = ({ user, onLogout, onUserUpdated }) => {
  const [stats, setStats] = useState<any>({});
  const [requests, setRequests] = useState<any[]>([]);
  const [selectedReq, setSelectedReq] = useState<any>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [comments, setComments] = useState("");
  const [rejectionReason, setRejectionReason] = useState("");
  const [internalNotes, setInternalNotes] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [jobProgress, setJobProgress] = useState<{ status: string; processed: number; total: number } | null>(null);
  const [editName, setEditName] = useState("");
  const [editDept, setEditDept] = useState("");
  const [loadingPage, setLoadingPage] = useState(false);
  const [busyAction, setBusyAction] = useState(false);
  const [flagReason, setFlagReason] = useState("");
  const [queueFilter, setQueueFilter] = useState<"awaiting" | "UNDER_REVIEW" | "ADDITIONAL_INFO_REQUIRED" | "ISSUED" | "all">("awaiting");

  // Batch verification state
  const [batchScope, setBatchScope] = useState<"SINGLE" | "GROUP" | "DEPARTMENT">("GROUP");
  const [batchRegs, setBatchRegs] = useState("");
  const [batchDept, setBatchDept] = useState("");
  const [batchResult, setBatchResult] = useState<any>(null);

  const perms = user.faculty_permissions;

  const syncFacultyData = useCallback(async (_tab: string, signal?: AbortSignal, silent = false) => {
    if (!silent) setLoadingPage(true);
    try {
      const reqOpts = { signal, silentBackground: silent };
      const [d, r, me] = await Promise.all([
        apiRequest("/api/faculty/dashboard/", reqOpts),
        apiRequest("/api/faculty/requests/", reqOpts),
        apiRequest<{ user?: PortalUser }>("/api/auth/me/", reqOpts).catch(() => null),
      ]);
      setStats(d);
      setRequests(r.results || []);
      if (me?.user) {
        onUserUpdated(me.user);
      }
    } catch (e: any) {
      if (!e?.isAborted) {
        setErr(e?.message || "Failed to load faculty portal data.");
      }
      throw e;
    } finally {
      if (!silent) setLoadingPage(false);
    }
  }, [onUserUpdated]);

  const { activeNav, setActiveNav, lastSyncedAt, refreshNow } = usePortalSync(
    FACULTY_NAV.map((n) => n.key),
    "dashboard",
    syncFacultyData
  );

  const loadData = () => refreshNow(false).catch(() => {});

  const openRequest = async (reqId: string) => {
    setErr("");
    setMsg("");
    setLoadingPage(true);
    try {
      const res = await apiRequest(`/api/faculty/requests/${reqId}/`);
      setSelectedReq(res.request);
      setEditName(res.request.student_name || "");
      setEditDept(res.request.department || "");
      setComments(res.request.faculty_comments || "");
      setInternalNotes(res.request.internal_notes || "");
      setRejectionReason(res.request.rejection_reason || "");
      setFlagReason(res.request.mismatch_flag_reason || "");
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setLoadingPage(false);
    }
  };

  const submitDecision = async (decision: "approve" | "reject" | "under_review" | "request_info" | "flag_mismatch" | "save_remarks") => {
    if (!selectedReq) return;
    if (decision === "approve") {
      const mm = selectedReq.verification_report?.summary?.mismatches ?? 0;
      const warn = mm > 0
        ? `This request has ${mm} Master Data mismatch(es). Are you sure you want to APPROVE it?`
        : `Confirm approving request ${selectedReq.reference_number} for ${selectedReq.student_name}?`;
      if (!window.confirm(warn)) return;
    } else if (decision === "reject") {
      if (!rejectionReason.trim() && !comments.trim()) {
        setErr("Enter a clear Rejection Reason before rejecting this application.");
        return;
      }
      if (!window.confirm(`Confirm rejecting request ${selectedReq.reference_number}?`)) return;
    }
    setErr("");
    setMsg("");
    setBusyAction(true);
    try {
      const res = await apiRequest<{ request: any }>(
        `/api/faculty/requests/${selectedReq.id}/decision/`,
        {
          method: "POST",
          body: JSON.stringify({
            decision,
            comments,
            rejection_reason: rejectionReason,
            internal_notes: internalNotes,
            flag_reason: flagReason,
            version: selectedReq.version,
          }),
        }
      );
      setSelectedReq((prev: any) => ({
        ...res.request,
        verification_report: res.request?.verification_report ?? prev?.verification_report,
        student_master_fields: res.request?.student_master_fields ?? prev?.student_master_fields,
      }));
      setMsg(
        decision === "flag_mismatch"
          ? "Database mismatch flagged for Administrator review."
          : decision === "under_review"
          ? "Application marked as Under Review."
          : decision === "save_remarks"
          ? "Pending review remarks saved."
          : `Request updated: ${res.request.status_label}`
      );
      await loadData();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusyAction(false);
    }
  };

  const toggleStudentDownload = async (certId: string, enabled: boolean) => {
    setErr("");
    setMsg("");
    setBusyAction(true);
    try {
      const res = await apiRequest<{ request: any }>(
        `/api/certificates/${certId}/download-permission/`,
        {
          method: "POST",
          body: JSON.stringify({ enabled }),
        }
      );
      if (selectedReq?.id === res.request?.id) {
        setSelectedReq((prev: any) => ({
          ...res.request,
          verification_report: res.request?.verification_report ?? prev?.verification_report,
          student_master_fields: res.request?.student_master_fields ?? prev?.student_master_fields,
        }));
      }
      setMsg(`Student Download ${enabled ? "Enabled" : "Disabled"} for ${res.request.issued_certificate?.certificate_number}.`);
      await loadData();
    } catch (e: any) {
      setErr(e?.message || "Failed to update download permission.");
    } finally {
      setBusyAction(false);
    }
  };

  const runBatchVerification = async (e: React.FormEvent) => {
    e.preventDefault();
    setErr("");
    setMsg("");
    setBusyAction(true);
    try {
      const regList = batchRegs
        .split(/[\s,;]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await apiRequest<any>("/api/faculty/record-verifications/", {
        method: "POST",
        body: JSON.stringify({
          scope_type: batchScope,
          register_numbers: regList,
          department: batchDept,
        }),
      });
      setBatchResult(res);
      if (res.status === "PENDING" || res.status === "PROCESSING") {
        const poll = async () => {
          try {
            const st = await apiRequest<any>(`/api/faculty/record-verifications/${res.batch_id}/`);
            setBatchResult(st);
            if (st.status === "PENDING" || st.status === "PROCESSING") {
              setTimeout(poll, 700);
            } else if (st.status === "FAILED") {
              setErr(st.error || "Batch verification failed.");
            }
          } catch (pollErr: any) {
            setErr(pollErr?.message || "Failed to poll verification status.");
          }
        };
        setTimeout(poll, 500);
      }
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusyAction(false);
    }
  };

  const generateSingle = async (reqId: string) => {
    setErr("");
    setMsg("");
    setBusyAction(true);
    try {
      const res = await apiRequest<{ request: any }>(
        `/api/faculty/requests/${reqId}/generate/`,
        { method: "POST" }
      );
      setSelectedReq((prev: any) => ({
        ...res.request,
        verification_report: res.request?.verification_report ?? prev?.verification_report,
        student_master_fields: res.request?.student_master_fields ?? prev?.student_master_fields,
      }));
      setMsg(`Generated Certificate: ${res.request.issued_certificate?.certificate_number}`);
      await loadData();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusyAction(false);
    }
  };

  const generateBatch = async () => {
    if (selectedIds.length === 0) return;
    setErr("");
    setMsg("");
    setBusyAction(true);
    try {
      const queued = await apiRequest<{ job_id: string; status: string; total_items: number }>(
        "/api/faculty/requests/batch-generate-job/",
        { method: "POST", body: JSON.stringify({ request_ids: selectedIds }) }
      );
      setJobProgress({ status: queued.status, processed: 0, total: queued.total_items });
      const poll = async () => {
        try {
          const st = await apiRequest<any>(`/api/faculty/jobs/${queued.job_id}/`);
          setJobProgress({ status: st.status, processed: st.processed_items, total: st.total_items });
          if (st.status === "COMPLETED") {
            const issuedCount = st.result?.generated?.length ?? st.result?.succeeded?.length ?? 0;
            const failedCount = st.result?.failed?.length ?? 0;
            setMsg(`Batch Generation Completed: ${issuedCount} issued, ${failedCount} failed.`);
            setSelectedIds([]);
            setBusyAction(false);
            await loadData();
          } else if (st.status === "FAILED" || st.status === "CANCELLED") {
            setErr(st.error || `Batch generation ${st.status.toLowerCase()}.`);
            setBusyAction(false);
          } else {
            setTimeout(poll, 800);
          }
        } catch (pollErr: any) {
          setErr(pollErr?.message || "Failed to poll batch job status.");
          setBusyAction(false);
        }
      };
      setTimeout(poll, 500);
    } catch (e: any) {
      setErr(e.message);
      setBusyAction(false);
    }
  };

  const canFacultyGenerateRequest = (r: any): boolean =>
    Boolean(perms?.can_generate_certificates) &&
    r?.certificate_type_workflow?.faculty_can_generate !== false &&
    !(r?.issued_certificate && !r?.issued_certificate?.is_revoked) &&
    (r?.status === "ADMIN_APPROVED" ||
      r?.status === "GENERATION_PENDING" ||
      (!r?.certificate_type_workflow?.require_admin_approval && r?.status === "APPROVED"));

  const approveAndGenerate = async (reqObj: any) => {
    if (!reqObj) return;
    const mm = reqObj.verification_report?.summary?.mismatches ?? 0;
    const warn = mm > 0
      ? `This request has ${mm} Master Data mismatch(es). Approve and generate certificate PDF for ${reqObj.reference_number}?`
      : `Confirm approving and generating certificate PDF for ${reqObj.reference_number} (${reqObj.student_name})?`;
    if (!window.confirm(warn)) return;
    setErr("");
    setMsg("");
    setBusyAction(true);
    try {
      const decRes = await apiRequest<{ request: any }>(
        `/api/faculty/requests/${reqObj.id}/decision/`,
        {
          method: "POST",
          body: JSON.stringify({
            decision: "approve",
            comments,
            rejection_reason: rejectionReason,
            internal_notes: internalNotes,
            flag_reason: flagReason,
            version: reqObj.version,
          }),
        }
      );
      if (decRes.request?.status === "PENDING_ADMIN_APPROVAL") {
        setSelectedReq((prev: any) => ({
          ...decRes.request,
          verification_report: decRes.request?.verification_report ?? prev?.verification_report,
          student_master_fields: decRes.request?.student_master_fields ?? prev?.student_master_fields,
        }));
        setMsg("Request approved by Faculty and forwarded to Administrator approval before PDF generation.");
        await loadData();
        return;
      }
      const genRes = await apiRequest<{ request: any }>(
        `/api/faculty/requests/${reqObj.id}/generate/`,
        { method: "POST" }
      );
      setSelectedReq((prev: any) => ({
        ...genRes.request,
        verification_report: genRes.request?.verification_report ?? prev?.verification_report,
        student_master_fields: genRes.request?.student_master_fields ?? prev?.student_master_fields,
      }));
      setMsg(`Approved & Generated Certificate: ${genRes.request.issued_certificate?.certificate_number}`);
      await loadData();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusyAction(false);
    }
  };

  const stageBadgeClass = (st: string) => {
    if (st === "ISSUED" || st === "APPROVED" || st === "ADMIN_APPROVED") return "cms-badge cms-badge-ok";
    if (st === "REJECTED" || st === "REVOKED") return "cms-badge cms-badge-danger";
    if (st === "PENDING_ADMIN_APPROVAL" || st === "ADDITIONAL_INFO_REQUIRED") return "cms-badge cms-badge-warn";
    return "cms-badge cms-badge-pending";
  };

  const columns: ColumnDef<any>[] = [
    {
      key: "student_name",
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
      header: "Workflow Stage",
      render: (r) => <span className={stageBadgeClass(r.status)}>{r.status_label}</span>,
    },
    {
      key: "master_data_sourced",
      header: "Record Check",
      render: (r) =>
        r.mismatch_flagged ? (
          <span className="cms-badge cms-badge-danger">Mismatch Flagged</span>
        ) : r.master_data_sourced ? (
          <span className="cms-badge cms-badge-ok">Master Data Linked</span>
        ) : (
          <span className="cms-badge cms-badge-neutral">Historical</span>
        ),
    },
    {
      key: "action",
      header: "Action",
      render: (r) => (
        <div className="d-flex gap-1 flex-wrap align-items-center">
          <button
            type="button"
            className="btn btn-sm cms-btn cms-btn-primary"
            onClick={() => openRequest(r.id)}
          >
            Inspect
          </button>
          {canFacultyGenerateRequest(r) && (
            <button
              type="button"
              className="btn btn-sm cms-btn cms-btn-success"
              disabled={busyAction}
              onClick={() => generateSingle(r.id)}
            >
              Generate PDF
            </button>
          )}
          {r.issued_certificate && !r.issued_certificate.is_revoked && (
            <>
              <span className={`cms-badge ${r.issued_certificate.student_download_enabled ? "cms-badge-ok" : "cms-badge-warn"}`}>
                Student Download: {r.issued_certificate.student_download_enabled ? "Enabled" : "Disabled"}
              </span>
              {perms?.can_approve || perms?.can_generate_certificates ? (
                <button
                  type="button"
                  className={`btn btn-sm cms-btn ${r.issued_certificate.student_download_enabled ? "btn-outline-danger" : "cms-btn-success"}`}
                  disabled={busyAction}
                  onClick={() =>
                    toggleStudentDownload(r.issued_certificate.id, !r.issued_certificate.student_download_enabled)
                  }
                >
                  {r.issued_certificate.student_download_enabled ? "Disable Download" : "Enable Download"}
                </button>
              ) : null}
              <a
                className="btn btn-sm btn-outline-secondary cms-btn"
                href={withPortalParam(`/api/certificates/${r.issued_certificate.id}/download/`)}
              >
                PDF
              </a>
            </>
          )}
        </div>
      ),
    },
  ];

  return (
      <PortalShell
      user={user}
      navItems={FACULTY_NAV}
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
          <button type="button" className="btn btn-sm btn-outline-danger cms-btn" onClick={loadData}>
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
              <div className="cms-kpi-value">{stats.pending ?? 0}</div>
            </div>
            <div className="cms-kpi-card">
              <div className="cms-kpi-label">Awaiting Admin Approval</div>
              <div className="cms-kpi-value">{stats.pending_admin_approval ?? 0}</div>
            </div>
            <div className="cms-kpi-card ok">
              <div className="cms-kpi-label">Ready to Generate</div>
              <div className="cms-kpi-value">{stats.awaiting_generation ?? 0}</div>
            </div>
            <div className="cms-kpi-card ok">
              <div className="cms-kpi-label">Issued Certificates</div>
              <div className="cms-kpi-value">{stats.issued ?? 0}</div>
            </div>
            <div className="cms-kpi-card danger">
              <div className="cms-kpi-label">Rejected Requests</div>
              <div className="cms-kpi-value">{stats.rejected ?? 0}</div>
            </div>
          </div>

          <div className="cms-box">
            <div className="cms-box-header">
              <span>Faculty Workflow Summary & Queue Breakdown</span>
              <button
                type="button"
                className="btn btn-sm btn-light cms-btn"
                onClick={() => setActiveNav("requests")}
              >
                Open Review Queue →
              </button>
            </div>
            <div className="cms-box-body p-2">
              {loadingPage ? (
                <CmsSkeletonTable rows={6} cols={4} />
              ) : (
                <div className="table-responsive">
                  <table className="table table-bordered table-sm mb-0">
                    <thead>
                      <tr>
                        <th>Workflow Stage</th>
                        <th>What Needs To Happen</th>
                        <th style={{ width: 90 }}>Count</th>
                        <th style={{ width: 140 }}>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <td><span className="cms-badge cms-badge-pending">Pending / Under Review</span></td>
                        <td className="small">Compare student answers against Master Data and approve, request info, or reject.</td>
                        <td><strong>{stats.pending ?? 0}</strong></td>
                        <td>
                          <button type="button" className="btn btn-sm cms-btn cms-btn-primary" onClick={() => setActiveNav("requests")}>
                            Review Queue
                          </button>
                        </td>
                      </tr>
                      <tr>
                        <td><span className="cms-badge cms-badge-warn">Awaiting Admin</span></td>
                        <td className="small">Faculty reviewed; waiting for final Administrator approval before issuance.</td>
                        <td><strong>{stats.pending_admin_approval ?? 0}</strong></td>
                        <td><span className="small text-muted">Admin Queue</span></td>
                      </tr>
                      <tr>
                        <td><span className="cms-badge cms-badge-ok">Ready for Generation</span></td>
                        <td className="small">Fully approved requests ready for single or batch PDF certificate generation.</td>
                        <td><strong>{stats.awaiting_generation ?? 0}</strong></td>
                        <td>
                          <button type="button" className="btn btn-sm cms-btn cms-btn-success" onClick={() => setActiveNav("approved")}>
                            Open Generation
                          </button>
                        </td>
                      </tr>
                      <tr>
                        <td><span className="cms-badge cms-badge-ok">Issued</span></td>
                        <td className="small">Verified PDF generated and stored securely on the server.</td>
                        <td><strong>{stats.issued ?? 0}</strong></td>
                        <td>
                          <button type="button" className="btn btn-sm btn-outline-secondary cms-btn" onClick={() => setActiveNav("approved")}>
                            View Issued
                          </button>
                        </td>
                      </tr>
                      <tr>
                        <td><span className="cms-badge cms-badge-danger">Rejected</span></td>
                        <td className="small">Returned to student with recorded rejection reasoning.</td>
                        <td><strong>{stats.rejected ?? 0}</strong></td>
                        <td><span className="small text-muted">Closed</span></td>
                      </tr>
                      <tr>
                        <td><span className="cms-badge cms-badge-neutral">Total Assigned Scope</span></td>
                        <td className="small">All historical & active certificate requests within your faculty permissions.</td>
                        <td><strong>{stats.incoming ?? 0}</strong></td>
                        <td>
                          <button type="button" className="btn btn-sm btn-outline-secondary cms-btn" onClick={() => setActiveNav("verify")}>
                            Batch Verify
                          </button>
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </>
      )}

      {selectedReq && (activeNav === "requests" || activeNav === "approved") && (() => {
        const decisionInfo = selectedReq.verification_report?.sections?.faculty_decision;

        return (
        <div className="cms-box mb-3">
          <div className="cms-box-header">
            <span>Inspect Application — {selectedReq.reference_number} ({selectedReq.status_label})</span>
            <button
              type="button"
              className="btn btn-sm btn-light cms-btn"
              onClick={() => setSelectedReq(null)}
            >
              Close
            </button>
          </div>
          <div className="cms-box-body">
            <InspectionComparisonPanel
              requestData={selectedReq}
              masterFields={selectedReq.student_master_fields}
            />

            {/* Decision & Remarks */}
            <div className="mt-3 border p-2 bg-light">
              <h6 className="fw-bold border-bottom pb-1">Reviewer Decision & Remarks</h6>
              {decisionInfo?.reviewed_by && (
                <div className="small text-muted mb-2">
                  Last updated by <strong>{decisionInfo.reviewed_by}</strong> at{" "}
                  {decisionInfo.reviewed_at ? new Date(decisionInfo.reviewed_at).toLocaleString() : "—"}
                  {decisionInfo.mismatch_flagged && (
                    <span className="ms-2 badge bg-danger">Mismatch Flagged: {decisionInfo.mismatch_flag_reason}</span>
                  )}
                </div>
              )}
              <div className="row g-2">
                <div className="col-md-3">
                  <label className="form-label small mb-1">Reviewer Remarks (Visible to Student)</label>
                  <input type="text" className="form-control form-control-sm" value={comments} onChange={(e) => setComments(e.target.value)} />
                </div>
                <div className="col-md-3">
                  <label className="form-label small mb-1">Rejection Reason (Required to Reject)</label>
                  <input type="text" className="form-control form-control-sm" value={rejectionReason} onChange={(e) => setRejectionReason(e.target.value)} />
                </div>
                <div className="col-md-3">
                  <label className="form-label small mb-1">Internal Notes (Faculty/Admin Only)</label>
                  <input type="text" className="form-control form-control-sm" value={internalNotes} onChange={(e) => setInternalNotes(e.target.value)} />
                </div>
                <div className="col-md-3">
                  <label className="form-label small mb-1">Master Data Mismatch Note</label>
                  <input type="text" className="form-control form-control-sm" value={flagReason} onChange={(e) => setFlagReason(e.target.value)} placeholder="Describe DB discrepancy" />
                </div>
              </div>
            </div>

            <div className="mt-3 d-flex gap-2 flex-wrap align-items-center">
              {!perms?.can_approve && !perms?.can_reject && (
                <span className="small text-muted">
                  Approval &amp; rejection permissions are currently disabled for your account — ask an Administrator to enable them under Users &amp; Roles.
                </span>
              )}
              {perms?.can_approve && (
                <button
                  type="button"
                  className="btn cms-btn cms-btn-success"
                  disabled={busyAction || !["SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED"].includes(selectedReq.status)}
                  onClick={() => submitDecision("approve")}
                >
                  {busyAction ? <CmsInlineSpinner label="Processing..." /> : "Approve"}
                </button>
              )}
              {perms?.can_approve &&
                perms?.can_generate_certificates &&
                selectedReq.certificate_type_workflow?.faculty_can_generate !== false &&
                !selectedReq.certificate_type_workflow?.require_admin_approval &&
                ["SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED"].includes(selectedReq.status) && (
                <button
                  type="button"
                  className="btn cms-btn cms-btn-primary"
                  disabled={busyAction}
                  onClick={() => approveAndGenerate(selectedReq)}
                >
                  Approve &amp; Generate PDF
                </button>
              )}
              <button
                type="button"
                className="btn cms-btn cms-btn-warning"
                disabled={busyAction || !["SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED"].includes(selectedReq.status) || selectedReq.status === "UNDER_REVIEW"}
                onClick={() => submitDecision("under_review")}
              >
                Under Review
              </button>
              {perms?.can_reject && (
                <button
                  type="button"
                  className="btn cms-btn cms-btn-danger"
                  disabled={busyAction || !["SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED"].includes(selectedReq.status)}
                  onClick={() => submitDecision("reject")}
                >
                  Reject
                </button>
              )}
              {perms?.can_request_info && (
                <button
                  type="button"
                  className="btn cms-btn btn-outline-warning text-dark"
                  disabled={busyAction || !["SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED"].includes(selectedReq.status)}
                  onClick={() => submitDecision("request_info")}
                >
                  Request Additional Info
                </button>
              )}
              <button
                type="button"
                className="btn cms-btn btn-outline-danger"
                disabled={busyAction}
                onClick={() => submitDecision("flag_mismatch")}
              >
                Flag Mismatch
              </button>
              {perms?.can_edit_student_info && (
                <div className="d-flex gap-1 align-items-center">
                  <input className="form-control form-control-sm" style={{ maxWidth: 160 }} value={editName} onChange={(e) => setEditName(e.target.value)} placeholder="Flag Name Correction" />
                  <input className="form-control form-control-sm" style={{ maxWidth: 130 }} value={editDept} onChange={(e) => setEditDept(e.target.value)} placeholder="Flag Dept Correction" />
                  <button
                    type="button"
                    className="btn btn-sm cms-btn btn-outline-primary"
                    disabled={busyAction}
                    onClick={async () => {
                      const res = await apiRequest<{ request: any }>(`/api/faculty/requests/${selectedReq.id}/`, {
                        method: "PATCH",
                        body: JSON.stringify({ full_name: editName, department: editDept }),
                      });
                      setSelectedReq((prev: any) => ({
                        ...res.request,
                        verification_report: res.request?.verification_report ?? prev?.verification_report,
                        student_master_fields: res.request?.student_master_fields ?? prev?.student_master_fields,
                      }));
                      setMsg("Discrepancy / correction flagged for Master Data review by Administration.");
                      await loadData();
                    }}
                  >
                    Flag Correction
                  </button>
                </div>
              )}
              {canFacultyGenerateRequest(selectedReq) && (
                <button type="button" className="btn cms-btn cms-btn-primary" disabled={busyAction} onClick={() => generateSingle(selectedReq.id)}>
                  Generate Certificate PDF
                </button>
              )}
              {!perms?.can_generate_certificates &&
                !selectedReq.issued_certificate &&
                (selectedReq.status === "APPROVED" || selectedReq.status === "ADMIN_APPROVED" || selectedReq.status === "GENERATION_PENDING") && (
                <span className="small text-muted">
                  PDF generation permission (&ldquo;Generate&rdquo;) is disabled for this faculty account.
                </span>
              )}
              {selectedReq.issued_certificate && !selectedReq.issued_certificate.is_revoked && (
                <>
                  <span className={`cms-badge ${selectedReq.issued_certificate.student_download_enabled ? "cms-badge-ok" : "cms-badge-warn"}`}>
                    Student Download: {selectedReq.issued_certificate.student_download_enabled ? "Enabled" : "Disabled"}
                  </span>
                  {(perms?.can_approve || perms?.can_generate_certificates) && (
                    <button
                      type="button"
                      className={`btn btn-sm cms-btn ${selectedReq.issued_certificate.student_download_enabled ? "btn-outline-danger" : "cms-btn-success"}`}
                      disabled={busyAction}
                      onClick={() =>
                        toggleStudentDownload(
                          selectedReq.issued_certificate.id,
                          !selectedReq.issued_certificate.student_download_enabled
                        )
                      }
                    >
                      {selectedReq.issued_certificate.student_download_enabled ? "Disable Student Download" : "Enable Student Download"}
                    </button>
                  )}
                  <a className="btn btn-sm cms-btn cms-btn-primary" href={withPortalParam(`/api/certificates/${selectedReq.issued_certificate.id}/download/`)}>
                    Preview / Download PDF ({selectedReq.issued_certificate.certificate_number})
                  </a>
                </>
              )}
            </div>
            {(selectedReq.approval_history_json || []).length > 0 && (
              <div className="mt-3 pt-2 border-top">
                <h6 className="fw-bold small">Approval History</h6>
                <ul className="small mb-0 ps-3">
                  {selectedReq.approval_history_json.map((h: any, idx: number) => (
                    <li key={idx}>
                      <strong>{h.action}</strong> by {h.actor_name} ({h.actor_role}) — {h.timestamp?.slice(0, 19).replace("T", " ")}
                      {h.reason ? ` — "${h.reason}"` : ""}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </div>
        );
      })()}

      {activeNav === "requests" && (
        <>
          <div className="d-flex gap-1 flex-wrap mb-2 align-items-center">
            {(
              [
                ["awaiting", "Awaiting Faculty Action"],
                ["UNDER_REVIEW", "Under Review"],
                ["ADDITIONAL_INFO_REQUIRED", "Additional Info Requested"],
                ["ISSUED", "Issued"],
                ["all", "All Applications"],
              ] as const
            ).map(([k, lbl]) => (
              <button
                key={k}
                type="button"
                className={`btn btn-sm cms-btn ${queueFilter === k ? "cms-btn-primary" : "btn-outline-secondary"}`}
                onClick={() => setQueueFilter(k)}
              >
                {lbl}
              </button>
            ))}
          </div>
          {loadingPage ? (
            <div className="cms-box p-3"><CmsSkeletonTable rows={6} cols={6} /></div>
          ) : (
            <DataTable
              title="Applications Awaiting Faculty Review"
              rows={requests.filter((r) => {
                if (queueFilter === "awaiting") {
                  return ["SUBMITTED", "UNDER_REVIEW", "ADDITIONAL_INFO_REQUIRED"].includes(r.status);
                }
                if (queueFilter === "all") return true;
                return r.status === queueFilter;
              })}
              columns={columns}
              rowKey={(r) => r.id}
              emptyText="No applications match this queue filter."
            />
          )}
        </>
      )}

      {activeNav === "verify" && (
        <div className="cms-box">
          <div className="cms-box-header">
            <span>Individual & Batch Official Record Verification</span>
          </div>
          <div className="cms-box-body">
            <form onSubmit={runBatchVerification} className="row g-2 align-items-end mb-3">
              <div className="col-md-2">
                <label className="form-label">Scope</label>
                <select className="form-select form-select-sm" value={batchScope} onChange={(e) => setBatchScope(e.target.value as any)}>
                  <option value="SINGLE">Single Student</option>
                  <option value="GROUP">Selected Group</option>
                  <option value="DEPARTMENT">Authorized Department</option>
                </select>
              </div>
              {batchScope !== "DEPARTMENT" ? (
                <div className="col-md-7">
                  <label className="form-label">Register Numbers (comma or newline separated)</label>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    value={batchRegs}
                    onChange={(e) => setBatchRegs(e.target.value)}
                    placeholder="e.g. 23001, 23002, 23003"
                    required
                  />
                </div>
              ) : (
                <div className="col-md-7">
                  <label className="form-label">Department</label>
                  <input
                    type="text"
                    className="form-control form-control-sm"
                    value={batchDept}
                    onChange={(e) => setBatchDept(e.target.value)}
                    placeholder="Enter department name from Master Data"
                    required
                  />
                </div>
              )}
              <div className="col-md-3">
                <button type="submit" className="btn btn-sm cms-btn cms-btn-primary w-100" disabled={busyAction}>
                  {busyAction ? <CmsInlineSpinner label="Requesting..." /> : "Verify Official Records"}
                </button>
              </div>
            </form>

            {batchResult && (
              <div>
                <CmsProgressBar
                  processed={batchResult.processed_count ?? 0}
                  total={batchResult.total_count ?? 0}
                  label={`Status: ${batchResult.status} (Matched: ${batchResult.matched_count ?? 0}, Missing: ${batchResult.missing_count ?? 0})`}
                />
                {batchResult.error_message && (
                  <div className="alert alert-warning rounded-0 py-2 mt-2">{batchResult.error_message}</div>
                )}
                {(batchResult.results || []).length > 0 && (
                  <div className="table-responsive mt-2">
                    <table className="table table-bordered table-sm">
                      <thead className="table-light">
                        <tr>
                          <th>Register Number</th>
                          <th>Status</th>
                          <th>Permitted Official Fields</th>
                        </tr>
                      </thead>
                      <tbody>
                        {batchResult.results.map((r: any, idx: number) => (
                          <tr key={idx}>
                            <td>{r.register_number}</td>
                            <td>
                              <span className={r.status === "FOUND" ? "cms-ver-badge cms-ver-match" : "cms-ver-badge cms-ver-mismatch"}>
                                {r.status}
                              </span>
                            </td>
                            <td className="small">
                              {Object.entries(r.fields || {}).map(([k, v]) => `${k}: ${v}`).join(" | ") || "—"}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>
      )}

      {activeNav === "approved" && (
        <>
          {jobProgress && (
            <div className="alert alert-info rounded-0 py-2">
              Background Generation Job ({jobProgress.status}): {jobProgress.processed} / {jobProgress.total} processed
            </div>
          )}
          {!perms?.can_generate_certificates && (
            <div className="alert alert-warning rounded-0 py-2">
              Certificate PDF generation is currently disabled for your faculty account. Ask an Administrator to enable <strong>Generate</strong> for your account under <strong>Users &amp; Roles</strong>.
            </div>
          )}
          <DataTable
            title="Approved Requests & Certificate Generation"
          rows={requests.filter((r) => r.status === "APPROVED" || r.status === "ADMIN_APPROVED" || r.status === "GENERATION_PENDING" || r.status === "ISSUED")}
          rowKey={(r) => r.id}
          headerActions={
            perms?.can_generate_certificates ? (
              <button type="button" className="btn btn-sm btn-light cms-btn" onClick={generateBatch}>
                Generate Selected ({selectedIds.length})
              </button>
            ) : undefined
          }
          columns={[
            {
              key: "sel",
              header: "Select",
              render: (r) =>
                canFacultyGenerateRequest(r) ? (
                  <input
                    type="checkbox"
                    checked={selectedIds.includes(r.id)}
                    onChange={(e) =>
                      setSelectedIds((prev) =>
                        e.target.checked ? [...prev, r.id] : prev.filter((x) => x !== r.id)
                      )
                    }
                  />
                ) : (
                  "-"
                ),
            },
            ...columns,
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
    </PortalShell>
  );
};
