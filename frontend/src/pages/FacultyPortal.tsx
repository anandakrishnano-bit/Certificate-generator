import React, { useEffect, useState } from "react";
import { apiRequest, PortalUser } from "../api/client";
import { ColumnDef, DataTable } from "../components/DataTable";
import { NavItem, PortalShell } from "../components/PortalShell";

interface FacultyPortalProps {
  user: PortalUser;
  onLogout: () => void;
}

const FACULTY_NAV: NavItem[] = [
  { key: "dashboard", label: "Dashboard", icon: "◔" },
  { key: "requests", label: "Incoming Requests", icon: "☰" },
  { key: "approved", label: "Approved & Generation", icon: "✓" },
  { key: "security", label: "Account & MFA", icon: "⚑" },
];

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

  const perms = user.faculty_permissions;

  const loadData = async () => {
    const [d, r] = await Promise.all([
      apiRequest("/api/faculty/dashboard/"),
      apiRequest("/api/faculty/requests/"),
    ]);
    setStats(d);
    setRequests(r.results || []);
  };

  useEffect(() => {
    loadData().catch((e) => setErr(e.message));
  }, []);

  const openRequest = async (reqId: string) => {
    setErr("");
    setMsg("");
    const res = await apiRequest(`/api/faculty/requests/${reqId}/`);
    setSelectedReq(res.request);
    setEditName(res.request.student_name || "");
    setEditDept(res.request.department || "");
    setComments(res.request.faculty_comments || "");
    setInternalNotes(res.request.internal_notes || "");
    setRejectionReason(res.request.rejection_reason || "");
  };

  const submitDecision = async (decision: "approve" | "reject" | "request_info") => {
    if (!selectedReq) return;
    setErr("");
    setMsg("");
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
          }),
        }
      );
      setSelectedReq(res.request);
      setMsg(`Request updated: ${res.request.status_label}`);
      await loadData();
    } catch (e: any) {
      setErr(e.message);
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
      {err && <div className="alert alert-danger rounded-0 py-2">{err}</div>}
      {msg && <div className="alert alert-success rounded-0 py-2">{msg}</div>}

      {activeNav === "dashboard" && (
        <div className="sis-box">
          <div className="sis-box-header">
            <span>Faculty Overview</span>
          </div>
          <div className="sis-box-body p-2">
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
          </div>
        </div>
      )}

      {selectedReq && (activeNav === "requests" || activeNav === "approved") && (
        <div className="sis-box">
          <div className="sis-box-header">
            <span>Request Review: {selectedReq.reference_number}</span>
            <button
              type="button"
              className="btn btn-sm btn-light sis-btn"
              onClick={() => setSelectedReq(null)}
            >
              Close
            </button>
          </div>
          <div className="sis-box-body">
            <div className="row g-3">
              <div className="col-md-6">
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
              <div className="col-md-6">
                <h6>Submitted Answers</h6>
                <table className="sis-kv-table">
                  <tbody>
                    {(selectedReq.answers_json || []).map((a: any, i: number) => (
                      <tr key={i}>
                        <td className="sis-kv-label">{a.question_text}</td>
                        <td>{a.answer}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="row g-2 mt-3">
              <div className="col-md-4">
                <label className="form-label">Faculty Comments (Visible to Student)</label>
                <input type="text" className="form-control" value={comments} onChange={(e) => setComments(e.target.value)} />
              </div>
              <div className="col-md-4">
                <label className="form-label">Rejection Reason (Required to Reject)</label>
                <input type="text" className="form-control" value={rejectionReason} onChange={(e) => setRejectionReason(e.target.value)} />
              </div>
              <div className="col-md-4">
                <label className="form-label">Internal Notes</label>
                <input type="text" className="form-control" value={internalNotes} onChange={(e) => setInternalNotes(e.target.value)} />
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
                  disabled={selectedReq.status === "APPROVED" || selectedReq.status === "ISSUED"}
                  onClick={() => submitDecision("approve")}
                >
                  Approve
                </button>
              )}
              {perms?.can_request_info && (
                <button
                  type="button"
                  className="btn sis-btn sis-btn-warning"
                  disabled={selectedReq.status === "ISSUED"}
                  onClick={() => submitDecision("request_info")}
                >
                  Request Additional Information
                </button>
              )}
              {perms?.can_reject && (
                <button
                  type="button"
                  className="btn sis-btn sis-btn-danger"
                  disabled={selectedReq.status === "ISSUED"}
                  onClick={() => submitDecision("reject")}
                >
                  Reject
                </button>
              )}
              {perms?.can_generate_certificates && selectedReq.status === "APPROVED" && (
                <button type="button" className="btn sis-btn sis-btn-primary" onClick={() => generateSingle(selectedReq.id)}>
                  Generate Certificate
                </button>
              )}
              {selectedReq.issued_certificate && (
                <a className="btn sis-btn sis-btn-primary" href={`/api/certificates/${selectedReq.issued_certificate.id}/download/`}>
                  Download Certificate ({selectedReq.issued_certificate.certificate_number})
                </a>
              )}
            </div>
          </div>
        </div>
      )}

      {activeNav === "requests" && (
        <DataTable title="Incoming Requests" rows={requests} columns={columns} rowKey={(r) => r.id} />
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
          rows={requests.filter((r) => r.status === "APPROVED" || r.status === "ISSUED")}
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
                r.status === "APPROVED" ? (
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
