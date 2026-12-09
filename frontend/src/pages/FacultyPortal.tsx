import React, { useEffect, useState } from "react";
import { apiRequest, PortalUser } from "../api/client";
import { ColumnDef, DataTable } from "../components/DataTable";
import { NavItem, PortalShell } from "../components/PortalShell";
import { SisInlineSpinner, SisProgressBar, SisSkeletonTable, SisTopProgress } from "../components/SisLoader";

interface FacultyPortalProps {
  user: PortalUser;
  onLogout: () => void;
}

const FACULTY_NAV: NavItem[] = [
  { key: "dashboard", label: "Dashboard", icon: "◔" },
  { key: "requests", label: "Incoming Requests", icon: "☰" },
  { key: "verify", label: "Record Verification", icon: "⇄" },
  { key: "approved", label: "Approved & Generation", icon: "✓" },
  { key: "security", label: "Account & MFA", icon: "⚑" },
];

const VERIFICATION_BADGE: Record<string, string> = {
  MATCH: "sis-ver-badge sis-ver-match",
  MISMATCH: "sis-ver-badge sis-ver-mismatch",
  MISSING_IN_STUDENT: "sis-ver-badge sis-ver-missing",
  MISSING_IN_DATABASE: "sis-ver-badge sis-ver-missing",
  MISSING_BOTH: "sis-ver-badge sis-ver-missing",
  NOT_IN_DATABASE: "sis-ver-badge sis-ver-na",
  NOT_APPLICABLE: "sis-ver-badge sis-ver-na",
  HUMAN_JUDGMENT: "sis-ver-badge sis-ver-missing",
  UNAVAILABLE: "sis-ver-badge sis-ver-unavailable",
};

export const FacultyPortal: React.FC<FacultyPortalProps> = ({ user, onLogout }) => {
  const [activeNav, setActiveNav] = useState("dashboard");
  const [stats, setStats] = useState<any>({});
  const [requests, setRequests] = useState<any[]>([]);
  const [selectedReq, setSelectedReq] = useState<any>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [comments, setComments] = useState("");
  const [rejectionReason, setRejectionReason] = useState("");
  const [internalNotes, setInternalNotes] = useState("");
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [mfaInfo, setMfaInfo] = useState<any>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [backupCodes, setBackupCodes] = useState<string[]>([]);
  const [jobProgress, setJobProgress] = useState<{ status: string; processed: number; total: number } | null>(null);
  const [editName, setEditName] = useState("");
  const [editDept, setEditDept] = useState("");
  const [loadingPage, setLoadingPage] = useState(false);
  const [busyAction, setBusyAction] = useState(false);
  const [flagReason, setFlagReason] = useState("");

  // Batch verification state
  const [batchScope, setBatchScope] = useState<"SINGLE" | "GROUP" | "DEPARTMENT">("GROUP");
  const [batchRegs, setBatchRegs] = useState("");
  const [batchDept, setBatchDept] = useState("");
  const [batchResult, setBatchResult] = useState<any>(null);

  const perms = user.faculty_permissions;

  const loadData = async () => {
    setLoadingPage(true);
    try {
      const [d, r] = await Promise.all([
        apiRequest("/api/faculty/dashboard/"),
        apiRequest("/api/faculty/requests/"),
      ]);
      setStats(d);
      setRequests(r.results || []);
    } finally {
      setLoadingPage(false);
    }
  };

  useEffect(() => {
    loadData().catch((e) => setErr(e.message));
  }, []);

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

  const submitDecision = async (decision: "approve" | "reject" | "request_info" | "flag_mismatch" | "save_remarks") => {
    if (!selectedReq) return;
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
          }),
        }
      );
      setSelectedReq(res.request);
      setMsg(
        decision === "flag_mismatch"
          ? "Database mismatch flagged for Administrator review."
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
          const st = await apiRequest<any>(`/api/faculty/record-verifications/${res.batch_id}/`);
          setBatchResult(st);
          if (st.status === "PENDING" || st.status === "PROCESSING") {
            setTimeout(poll, 700);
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
    try {
      const res = await apiRequest<{ request: any }>(
        `/api/faculty/requests/${reqId}/generate/`,
        { method: "POST" }
      );
      setSelectedReq(res.request);
      setMsg(`Generated Certificate: ${res.request.issued_certificate?.certificate_number}`);
      await loadData();
    } catch (e: any) {
      setErr(e.message);
    }
  };

  const generateBatch = async () => {
    if (selectedIds.length === 0) return;
    setErr("");
    setMsg("");
    try {
      const queued = await apiRequest<{ job_id: string; status: string; total_items: number }>(
        "/api/faculty/requests/batch-generate-job/",
        { method: "POST", body: JSON.stringify({ request_ids: selectedIds }) }
      );
      setJobProgress({ status: queued.status, processed: 0, total: queued.total_items });
      const poll = async () => {
        const st = await apiRequest<any>(`/api/faculty/jobs/${queued.job_id}/`);
        setJobProgress({ status: st.status, processed: st.processed_items, total: st.total_items });
        if (st.status === "COMPLETED") {
          setMsg(`Batch Generation Completed: ${st.result?.succeeded?.length ?? 0} issued, ${st.result?.failed?.length ?? 0} failed.`);
          setSelectedIds([]);
          await loadData();
        } else if (st.status === "FAILED") {
          setErr(st.error || "Batch generation failed.");
        } else {
          setTimeout(poll, 800);
        }
      };
      setTimeout(poll, 500);
    } catch (e: any) {
      setErr(e.message);
    }
  };

  const columns: ColumnDef<any>[] = [
    { key: "reference_number", header: "Request ID", render: (r) => r.reference_number },
    { key: "student_name", header: "Student Name", render: (r) => r.student_name },
    { key: "registration_number", header: "Registration Number", render: (r) => r.registration_number },
    { key: "certificate_type_name", header: "Certificate Type", render: (r) => r.certificate_type_name },
    { key: "submitted_at", header: "Submission Date", render: (r) => r.submitted_at?.slice(0, 10) },
    { key: "status_label", header: "Current Status", render: (r) => r.status_label },
    {
      key: "action",
      header: "Action",
      render: (r) => (
        <button
          type="button"
          className="btn btn-sm sis-btn sis-btn-primary"
          onClick={() => openRequest(r.id)}
        >
          Open
        </button>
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
    >
      <SisTopProgress active={loadingPage || busyAction} />
      {err && <div className="alert alert-danger rounded-0 py-2">{err}</div>}
      {msg && <div className="alert alert-success rounded-0 py-2">{msg}</div>}

      {activeNav === "dashboard" && (
        <div className="sis-box">
          <div className="sis-box-header">
            <span>Faculty Overview</span>
          </div>
          <div className="sis-box-body p-2">
            {loadingPage ? (
              <SisSkeletonTable rows={6} cols={2} />
            ) : (
              <table className="sis-kv-table">
                <tbody>
                  <tr><td className="sis-kv-label">Incoming Requests</td><td>{stats.incoming ?? 0}</td></tr>
                  <tr><td className="sis-kv-label">Pending Requests</td><td>{stats.pending ?? 0}</td></tr>
                  <tr><td className="sis-kv-label">Under Review</td><td>{stats.under_review ?? 0}</td></tr>
                  <tr><td className="sis-kv-label">Approved Requests</td><td>{stats.approved ?? 0}</td></tr>
                  <tr><td className="sis-kv-label">Rejected Requests</td><td>{stats.rejected ?? 0}</td></tr>
                  <tr><td className="sis-kv-label">Awaiting Certificate Generation</td><td>{stats.awaiting_generation ?? 0}</td></tr>
                  <tr><td className="sis-kv-label">Issued Certificates</td><td>{stats.issued ?? 0}</td></tr>
                </tbody>
              </table>
            )}
          </div>
        </div>
      )}

      {selectedReq && (activeNav === "requests" || activeNav === "approved") && (() => {
        const vr = selectedReq.verification_report;
        const sec = vr?.sections;
        const sbsRows: any[] = sec?.side_by_side_verification || [];
        const missingItems: any[] = sec?.missing_information || [];
        const addDocs = sec?.additional_information_and_documents;
        const decisionInfo = sec?.faculty_decision;

        return (
        <div className="sis-box mb-3">
          <div className="sis-box-header">
            <span>Record Verification Viewer — {selectedReq.reference_number}</span>
            <button
              type="button"
              className="btn btn-sm btn-light sis-btn"
              onClick={() => setSelectedReq(null)}
            >
              Close
            </button>
          </div>
          <div className="sis-box-body">
            {vr && !vr.connector_available && (
              <div className="alert alert-warning rounded-0 py-2 mb-3">
                <strong>Official Verification Temporarily Unavailable:</strong>{" "}
                {vr.connector_error || "Administrator's local connector is offline. You may save a pending review, but cannot approve until verification completes."}
              </div>
            )}

            <div className="row g-3">
              {/* 1. Student Information */}
              <div className="col-md-6">
                <h6 className="fw-bold border-bottom pb-1">1. Student Information</h6>
                <table className="sis-kv-table">
                  <tbody>
                    <tr><td className="sis-kv-label">Student Name</td><td>{selectedReq.student_name}</td></tr>
                    <tr><td className="sis-kv-label">Registration Number</td><td>{selectedReq.registration_number}</td></tr>
                    <tr><td className="sis-kv-label">Department</td><td>{selectedReq.department}</td></tr>
                    <tr><td className="sis-kv-label">Certificate Type</td><td>{selectedReq.certificate_type_name}</td></tr>
                    <tr><td className="sis-kv-label">Status</td><td><strong>{selectedReq.status_label}</strong></td></tr>
                    <tr>
                      <td className="sis-kv-label">Eligibility Check</td>
                      <td>
                        {selectedReq.eligibility_passed ? "Passed" : `Flagged: ${selectedReq.eligibility_flags?.join("; ")}`}
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>

              {/* 2. Official Database Information */}
              <div className="col-md-6">
                <h6 className="fw-bold border-bottom pb-1">2. Official Database Information</h6>
                <table className="sis-kv-table">
                  <tbody>
                    <tr>
                      <td className="sis-kv-label">Record Status</td>
                      <td>
                        <strong>{vr?.official_record_status || "N/A"}</strong>{" "}
                        <span className="small text-muted">({vr?.official_source || "operational"})</span>
                      </td>
                    </tr>
                    {(selectedReq.student_master_fields || []).map((mf: any) => (
                      <tr key={mf.key}>
                        <td className="sis-kv-label">{mf.label}</td>
                        <td>{mf.value || <span className="text-muted">—</span>}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* 3. Student Responses */}
            <div className="mt-3">
              <h6 className="fw-bold border-bottom pb-1">3. Student Responses</h6>
              <table className="sis-kv-table">
                <tbody>
                  {(selectedReq.answers_json || []).map((a: any, i: number) => (
                    <tr key={i}>
                      <td className="sis-kv-label">{a.question_text}</td>
                      <td>{a.answer || <span className="text-muted">(Not answered)</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* 4. Side-by-Side Verification */}
            <div className="mt-3">
              <h6 className="fw-bold border-bottom pb-1">
                4. Side-by-Side Verification{" "}
                {vr?.summary && (
                  <span className="small fw-normal text-muted ms-2">
                    ({vr.summary.matches} Match, {vr.summary.mismatches} Mismatch, {vr.summary.missing_count} Missing)
                  </span>
                )}
              </h6>
              <div className="table-responsive">
                <table className="table table-bordered table-sm mb-0">
                  <thead className="table-light">
                    <tr>
                      <th>Question / Field</th>
                      <th>Official Database Record</th>
                      <th>Student's Submitted Answer</th>
                      <th>Verification</th>
                    </tr>
                  </thead>
                  <tbody>
                    {sbsRows.map((row, idx) => (
                      <tr key={idx}>
                        <td>{row.question}</td>
                        <td>
                          {row.official_value === null
                            ? <span className="text-muted">Not available</span>
                            : row.official_value || <span className="text-muted">(Empty)</span>}
                        </td>
                        <td>{row.student_value || <span className="text-muted">(Not answered)</span>}</td>
                        <td>
                          <span className={VERIFICATION_BADGE[row.status] || "sis-ver-badge sis-ver-na"}>
                            {row.status_label}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* 5. Missing Information & 6. Additional Information and Documents */}
            <div className="row g-3 mt-2">
              <div className="col-md-6">
                <h6 className="fw-bold border-bottom pb-1">5. Missing Information</h6>
                {missingItems.length === 0 ? (
                  <div className="small text-muted">No missing information detected.</div>
                ) : (
                  <ul className="small mb-0 ps-3">
                    {missingItems.map((m, i) => (
                      <li key={i}><strong>{m.field}:</strong> {m.issue}</li>
                    ))}
                  </ul>
                )}
              </div>
              <div className="col-md-6">
                <h6 className="fw-bold border-bottom pb-1">6. Additional Information and Documents</h6>
                {(addDocs?.additional_responses || []).map((ar: any, i: number) => (
                  <div key={i} className="small mb-1">
                    <strong>{ar.question}:</strong> {ar.answer || "—"}
                  </div>
                ))}
                {(addDocs?.attachments || []).length === 0 ? (
                  <div className="small text-muted">No supporting documents attached.</div>
                ) : (
                  <ul className="small mb-0 ps-3">
                    {addDocs.attachments.map((att: any) => (
                      <li key={att.id}>
                        <a href={`/api/attachments/${att.id}/download/`} target="_blank" rel="noreferrer">
                          {att.filename}
                        </a>{" "}
                        ({att.size_bytes} bytes)
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </div>

            {/* 7. Faculty Decision */}
            <div className="mt-3">
              <h6 className="fw-bold border-bottom pb-1">7. Faculty Decision & Audit</h6>
              {decisionInfo?.reviewed_by && (
                <div className="small text-muted mb-2">
                  Last reviewed by <strong>{decisionInfo.reviewed_by}</strong> at{" "}
                  {decisionInfo.reviewed_at ? new Date(decisionInfo.reviewed_at).toLocaleString() : "—"}
                  {decisionInfo.mismatch_flagged && (
                    <span className="ms-2 badge bg-danger">Mismatch Flagged: {decisionInfo.mismatch_flag_reason}</span>
                  )}
                </div>
              )}
              <div className="row g-2">
                <div className="col-md-3">
                  <label className="form-label">Faculty Comments (Visible to Student)</label>
                  <input type="text" className="form-control form-control-sm" value={comments} onChange={(e) => setComments(e.target.value)} />
                </div>
                <div className="col-md-3">
                  <label className="form-label">Rejection Reason (Required to Reject)</label>
                  <input type="text" className="form-control form-control-sm" value={rejectionReason} onChange={(e) => setRejectionReason(e.target.value)} />
                </div>
                <div className="col-md-3">
                  <label className="form-label">Internal Remarks</label>
                  <input type="text" className="form-control form-control-sm" value={internalNotes} onChange={(e) => setInternalNotes(e.target.value)} />
                </div>
                <div className="col-md-3">
                  <label className="form-label">Mismatch Flag Reason</label>
                  <input type="text" className="form-control form-control-sm" value={flagReason} onChange={(e) => setFlagReason(e.target.value)} placeholder="Describe DB discrepancy" />
                </div>
              </div>
            </div>

            <div className="mt-3 d-flex gap-2 flex-wrap">
              {perms?.can_edit_student_info && (
                <div className="d-flex gap-2 align-items-center mb-2">
                  <input className="form-control form-control-sm" style={{ maxWidth: 200 }} value={editName} onChange={(e) => setEditName(e.target.value)} placeholder="Student Name" />
                  <input className="form-control form-control-sm" style={{ maxWidth: 160 }} value={editDept} onChange={(e) => setEditDept(e.target.value)} placeholder="Department" />
                  <button
                    type="button"
                    className="btn btn-sm sis-btn btn-outline-primary"
                    disabled={busyAction}
                    onClick={async () => {
                      const res = await apiRequest<{ request: any }>(`/api/faculty/requests/${selectedReq.id}/`, {
                        method: "PATCH",
                        body: JSON.stringify({ full_name: editName, department: editDept }),
                      });
                      setSelectedReq(res.request);
                      setMsg("Student details updated.");
                      await loadData();
                    }}
                  >
                    Save Student Info
                  </button>
                </div>
              )}
              {perms?.can_approve && (
                <button
                  type="button"
                  className="btn sis-btn sis-btn-success"
                  disabled={busyAction || selectedReq.status === "APPROVED" || selectedReq.status === "ISSUED"}
                  onClick={() => submitDecision("approve")}
                >
                  {busyAction ? <SisInlineSpinner label="Processing..." /> : "Approve"}
                </button>
              )}
              {perms?.can_request_info && (
                <button
                  type="button"
                  className="btn sis-btn sis-btn-warning"
                  disabled={busyAction || selectedReq.status === "ISSUED"}
                  onClick={() => submitDecision("request_info")}
                >
                  Request Additional Information
                </button>
              )}
              {perms?.can_reject && (
                <button
                  type="button"
                  className="btn sis-btn sis-btn-danger"
                  disabled={busyAction || selectedReq.status === "ISSUED"}
                  onClick={() => submitDecision("reject")}
                >
                  Reject
                </button>
              )}
              <button
                type="button"
                className="btn sis-btn btn-outline-secondary"
                disabled={busyAction}
                onClick={() => submitDecision("save_remarks")}
              >
                Save Pending Review
              </button>
              <button
                type="button"
                className="btn sis-btn btn-outline-danger"
                disabled={busyAction}
                onClick={() => submitDecision("flag_mismatch")}
              >
                Flag Database Mismatch
              </button>
              {perms?.can_generate_certificates &&
                selectedReq.certificate_type_workflow?.faculty_can_generate !== false &&
                (selectedReq.status === "ADMIN_APPROVED" ||
                  (!selectedReq.certificate_type_workflow?.require_admin_approval && selectedReq.status === "APPROVED")) && (
                <button type="button" className="btn sis-btn sis-btn-primary" disabled={busyAction} onClick={() => generateSingle(selectedReq.id)}>
                  Generate Certificate
                </button>
              )}
              {selectedReq.issued_certificate && !selectedReq.issued_certificate.is_revoked && (
                <a className="btn sis-btn sis-btn-primary" href={`/api/certificates/${selectedReq.issued_certificate.id}/download/`}>
                  Download Certificate ({selectedReq.issued_certificate.certificate_number})
                </a>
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
        loadingPage ? (
          <div className="sis-box p-3"><SisSkeletonTable rows={6} cols={6} /></div>
        ) : (
          <DataTable title="Incoming Requests" rows={requests} columns={columns} rowKey={(r) => r.id} />
        )
      )}

      {activeNav === "verify" && (
        <div className="sis-box">
          <div className="sis-box-header">
            <span>Individual & Batch Official Record Verification</span>
          </div>
          <div className="sis-box-body">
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
                    placeholder="e.g. Mechanical"
                    required
                  />
                </div>
              )}
              <div className="col-md-3">
                <button type="submit" className="btn btn-sm sis-btn sis-btn-primary w-100" disabled={busyAction}>
                  {busyAction ? <SisInlineSpinner label="Requesting..." /> : "Verify Official Records"}
                </button>
              </div>
            </form>

            {batchResult && (
              <div>
                <SisProgressBar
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
                              <span className={r.status === "FOUND" ? "sis-ver-badge sis-ver-match" : "sis-ver-badge sis-ver-mismatch"}>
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
          <DataTable
            title="Approved Requests & Certificate Generation"
          rows={requests.filter((r) => r.status === "APPROVED" || r.status === "ADMIN_APPROVED" || r.status === "ISSUED")}
          rowKey={(r) => r.id}
          headerActions={
            perms?.can_generate_certificates ? (
              <button type="button" className="btn btn-sm btn-light sis-btn" onClick={generateBatch}>
                Generate Selected ({selectedIds.length})
              </button>
            ) : undefined
          }
          columns={[
            {
              key: "sel",
              header: "Select",
              render: (r) =>
                (r.status === "APPROVED" || r.status === "ADMIN_APPROVED") &&
                r.certificate_type_workflow?.faculty_can_generate !== false ? (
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
        <div className="sis-box">
          <div className="sis-box-header">
            <span>Multi-Factor Authentication (TOTP)</span>
          </div>
          <div className="sis-box-body">
            <p>MFA Status: <strong>{user.mfa_enabled ? "Enabled" : "Not Enabled"}</strong></p>
            {!user.mfa_enabled && (
              <>
                <button
                  type="button"
                  className="btn sis-btn sis-btn-primary mb-2"
                  onClick={async () => {
                    const res = await apiRequest("/api/auth/mfa/setup/", { method: "POST" });
                    setMfaInfo(res);
                  }}
                >
                  Initialize MFA Secret
                </button>
                {mfaInfo && (
                  <div className="p-2 border bg-light mt-2">
                    <div>Secret Key: <code>{mfaInfo.secret}</code></div>
                    <div className="mt-2 d-flex gap-2" style={{ maxWidth: 320 }}>
                      <input
                        type="text"
                        className="form-control"
                        placeholder="Enter 6-digit code"
                        value={mfaCode}
                        onChange={(e) => setMfaCode(e.target.value)}
                      />
                      <button
                        type="button"
                        className="btn sis-btn sis-btn-success"
                        onClick={async () => {
                          await apiRequest("/api/auth/mfa/enable/", {
                            method: "POST",
                            body: JSON.stringify({ code: mfaCode }),
                          });
                          setMsg("MFA Enabled.");
                        }}
                      >
                        Verify & Enable
                      </button>
                    </div>
                  </div>
                )}
              </>
            )}

            <hr />
            <h6>TOTP Backup Recovery Codes</h6>
            <button
              type="button"
              className="btn sis-btn btn-outline-secondary"
              onClick={async () => {
                const res = await apiRequest<{ backup_codes: string[] }>("/api/auth/mfa/backup-codes/", { method: "POST" });
                setBackupCodes(res.backup_codes || []);
              }}
            >
              Generate 8 Single-Use Backup Codes
            </button>
            {backupCodes.length > 0 && (
              <div className="mt-2 p-2 border bg-light">
                <code>{backupCodes.join("  |  ")}</code>
              </div>
            )}
          </div>
        </div>
      )}
    </PortalShell>
  );
};
