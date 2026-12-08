import React, { useEffect, useState } from "react";
import { apiRequest, PortalUser } from "../api/client";
import { ColumnDef, DataTable } from "../components/DataTable";
import { NavItem, PortalShell } from "../components/PortalShell";

interface StudentPortalProps {
  user: PortalUser;
  onLogout: () => void;
}

const STUDENT_NAV: NavItem[] = [
  { key: "dashboard", label: "Dashboard", icon: "◔" },
  { key: "apply", label: "Apply for Certificate", icon: "✎" },
  { key: "requests", label: "Certificate Requests", icon: "☰" },
  { key: "issued", label: "Issued Certificates", icon: "✓" },
  { key: "account", label: "Change Password", icon: "⚑" },
];

export const StudentPortal: React.FC<StudentPortalProps> = ({ user, onLogout }) => {
  const [activeNav, setActiveNav] = useState("dashboard");
  const [profile, setProfile] = useState<any>(null);
  const [notifications, setNotifications] = useState<any[]>([]);
  const [certTypes, setCertTypes] = useState<any[]>([]);
  const [requests, setRequests] = useState<any[]>([]);

  // Application form state
  const [selectedTypeId, setSelectedTypeId] = useState<string>("");
  const [questions, setQuestions] = useState<any[]>([]);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [attachmentFile, setAttachmentFile] = useState<File | null>(null);
  const [submitMsg, setSubmitMsg] = useState("");
  const [submitErr, setSubmitErr] = useState("");

  // Resubmission state
  const [resubmitReq, setResubmitReq] = useState<any>(null);
  const [resubmitAnswers, setResubmitAnswers] = useState<any[]>([]);

  // Change password
  const [curPw, setCurPw] = useState("");
  const [newPw, setNewPw] = useState("");
  const [pwMsg, setPwMsg] = useState("");

  const loadAll = async () => {
    const [prof, notifs, cts, reqs] = await Promise.all([
      apiRequest("/api/student/profile/"),
      apiRequest("/api/notifications/"),
      apiRequest("/api/student/certificate-types/"),
      apiRequest("/api/student/requests/"),
    ]);
    setProfile(prof);
    setNotifications(notifs.results || []);
    setCertTypes(cts.results || []);
    setRequests(reqs.results || []);
  };

  useEffect(() => {
    loadAll().catch(() => {});
  }, []);

  const loadQuestionsForType = async (typeId: string) => {
    setSelectedTypeId(typeId);
    const draftKey = `unicert_draft_${user.id}_${typeId}`;
    const savedDraft = sessionStorage.getItem(draftKey);
    setAnswers(savedDraft ? JSON.parse(savedDraft) : {});
    setSubmitErr("");
    setSubmitMsg("");
    if (!typeId) {
      setQuestions([]);
      return;
    }
    const res = await apiRequest(`/api/student/certificate-types/${typeId}/questions/`);
    setQuestions(res.questions || []);
  };

  const updateAnswer = (qid: string, val: string) => {
    setAnswers((prev) => {
      const next = { ...prev, [qid]: val };
      if (selectedTypeId) {
        sessionStorage.setItem(`unicert_draft_${user.id}_${selectedTypeId}`, JSON.stringify(next));
      }
      return next;
    });
  };

  const isQuestionVisible = (q: any): boolean => {
    const cond = q.conditional_rule_json;
    if (!cond || !cond.depends_on_order) return true;
    const depQ = questions.find((x) => x.order === Number(cond.depends_on_order));
    if (!depQ) return true;
    const depAns = (answers[depQ.id] || "").trim().toLowerCase();
    return depAns === String(cond.equals || "").trim().toLowerCase();
  };

  const handleSubmitRequest = async (e: React.FormEvent) => {
    e.preventDefault();
    setSubmitErr("");
    setSubmitMsg("");
    try {
      const payloadAnswers = questions
        .filter((q) => isQuestionVisible(q))
        .map((q) => ({
          question_id: q.id,
          order: q.order,
          question_text: q.question_text,
          answer: answers[q.id] || "",
        }));

      const res = await apiRequest<{ request: any }>("/api/student/requests/", {
        method: "POST",
        body: JSON.stringify({ certificate_type_id: selectedTypeId, answers: payloadAnswers }),
      });

      if (attachmentFile && res.request?.id) {
        const fd = new FormData();
        fd.append("file", attachmentFile);
        await apiRequest(`/api/student/requests/${res.request.id}/attachments/`, {
          method: "POST",
          body: fd,
        });
      }

      setSubmitMsg(
        `Request ${res.request.reference_number} submitted. Status: PENDING FACULTY REVIEW.`
      );
      if (selectedTypeId) {
        sessionStorage.removeItem(`unicert_draft_${user.id}_${selectedTypeId}`);
      }
      setSelectedTypeId("");
      setQuestions([]);
      setAnswers({});
      setAttachmentFile(null);
      await loadAll();
    } catch (err: any) {
      setSubmitErr(err.message || "Submission failed.");
    }
  };

  const handleResubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!resubmitReq) return;
    await apiRequest(`/api/student/requests/${resubmitReq.id}/resubmit/`, {
      method: "POST",
      body: JSON.stringify({ answers: resubmitAnswers }),
    });
    setResubmitReq(null);
    await loadAll();
  };

  const statusBadgeClass = (st: string) => {
    if (st === "ISSUED") return "sis-status-issued";
    if (st === "APPROVED") return "sis-status-approved";
    if (st === "REJECTED") return "sis-status-rejected";
    if (st === "ADDITIONAL_INFO_REQUIRED" || st === "UNDER_REVIEW") return "sis-status-review";
    return "sis-status-submitted";
  };

  const reqColumns: ColumnDef<any>[] = [
    { key: "reference_number", header: "Reference No", render: (r) => r.reference_number },
    { key: "certificate_type_name", header: "Certificate Type", render: (r) => r.certificate_type_name },
    {
      key: "submitted_at",
      header: "Submission Date",
      render: (r) => r.submitted_at?.slice(0, 10),
    },
    {
      key: "status",
      header: "Current Status",
      render: (r) => (
        <span className={`sis-status-pill ${statusBadgeClass(r.status)}`}>{r.status_label}</span>
      ),
    },
    {
      key: "faculty_comments",
      header: "Comments / Reason",
      render: (r) => r.rejection_reason || r.faculty_comments || "-",
    },
    {
      key: "actions",
      header: "Action",
      render: (r) => (
        <div className="d-flex gap-1">
          {r.status === "ADDITIONAL_INFO_REQUIRED" && (
            <button
              type="button"
              className="btn btn-sm sis-btn sis-btn-warning"
              onClick={() => {
                setResubmitReq(r);
                setResubmitAnswers(r.answers_json || []);
              }}
            >
              Update & Resubmit
            </button>
          )}
          {r.issued_certificate && (
            <a
              className="btn btn-sm sis-btn sis-btn-success"
              href={`/api/certificates/${r.issued_certificate.id}/download/`}
            >
              Download PDF
            </a>
          )}
        </div>
      ),
    },
  ];

  const issuedRows = requests.filter((r) => r.issued_certificate);

  return (
    <PortalShell
      user={user}
      navItems={STUDENT_NAV}
      activeKey={activeNav}
      onSelectNav={setActiveNav}
      onLogout={onLogout}
      unreadNotifications={notifications.filter((n) => !n.is_read).length}
    >
      {activeNav === "dashboard" && (
        <>
          <div className="sis-box">
            <div className="sis-box-header">
              <span>Notifications</span>
            </div>
            <div className="sis-green-strip">
              {notifications.length > 0
                ? `${notifications[0].title}: ${notifications[0].message}`
                : "No new certificate notifications."}
            </div>
          </div>

          <div className="row g-3">
            <div className="col-md-6">
              <div className="sis-box">
                <div className="sis-box-header">
                  <span>Personal Details</span>
                </div>
                <div className="sis-box-body p-2">
                  <table className="sis-kv-table">
                    <tbody>
                      <tr>
                        <td className="sis-kv-label">Register Number</td>
                        <td>{profile?.registration_number || user.registration_number}</td>
                      </tr>
                      <tr>
                        <td className="sis-kv-label">Name of the Student</td>
                        <td>{profile?.full_name || user.full_name}</td>
                      </tr>
                      <tr>
                        <td className="sis-kv-label">Department</td>
                        <td>{profile?.department || user.department || "-"}</td>
                      </tr>
                      <tr>
                        <td className="sis-kv-label">Email</td>
                        <td>{profile?.email || user.email || "-"}</td>
                      </tr>
                      {(profile?.fields || [])
                        .filter(
                          (f: any) =>
                            !["STUDENT_NAME", "REGISTER_NUMBER", "DEPARTMENT", "STUDENT_EMAIL"].includes(f.key)
                        )
                        .map((f: any) => (
                          <tr key={f.key}>
                            <td className="sis-kv-label">{f.label}</td>
                            <td>{f.value || "-"}</td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>

            <div className="col-md-6">
              <div className="sis-box">
                <div className="sis-box-header">
                  <span>Certificate Summary</span>
                </div>
                <div className="sis-box-body p-2">
                  <table className="sis-kv-table">
                    <tbody>
                      <tr>
                        <td className="sis-kv-label">Available Certificate Types</td>
                        <td>{certTypes.length}</td>
                      </tr>
                      <tr>
                        <td className="sis-kv-label">Total Submitted Requests</td>
                        <td>{requests.length}</td>
                      </tr>
                      <tr>
                        <td className="sis-kv-label">Pending Review</td>
                        <td>
                          {requests.filter((r) => r.status === "SUBMITTED" || r.status === "UNDER_REVIEW").length}
                        </td>
                      </tr>
                      <tr>
                        <td className="sis-kv-label">Issued Certificates</td>
                        <td>{issuedRows.length}</td>
                      </tr>
                    </tbody>
                  </table>
                  <div className="mt-2 d-flex gap-2">
                    <button
                      type="button"
                      className="btn sis-btn sis-btn-primary"
                      onClick={() => setActiveNav("apply")}
                    >
                      Apply for Certificate
                    </button>
                    <button
                      type="button"
                      className="btn sis-btn btn-outline-secondary"
                      onClick={() => setActiveNav("requests")}
                    >
                      View Request Status
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div className="sis-box">
            <div className="sis-box-header cyan">
              <span>Student Notifications</span>
            </div>
            <div className="sis-box-body">
              {notifications.length === 0 ? (
                <div className="text-muted">No notifications recorded.</div>
              ) : (
                <ul className="list-unstyled mb-0">
                  {notifications.slice(0, 5).map((n) => (
                    <li key={n.id} className="border-bottom py-1">
                      <strong>{n.title}:</strong> {n.message}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        </>
      )}

      {activeNav === "apply" && (
        <div className="sis-box">
          <div className="sis-box-header">
            <span>Apply for Certificate</span>
          </div>
          <div className="sis-box-body">
            {submitMsg && <div className="alert alert-success rounded-0 py-2">{submitMsg}</div>}
            {submitErr && <div className="alert alert-danger rounded-0 py-2">{submitErr}</div>}

            <div className="mb-3">
              <label className="form-label fw-semibold">Select Certificate Type</label>
              <select
                className="form-select"
                value={selectedTypeId}
                onChange={(e) => loadQuestionsForType(e.target.value)}
              >
                <option value="">-- Select Certificate Type --</option>
                {certTypes.map((ct) => (
                  <option key={ct.id} value={ct.id}>
                    {ct.name} ({ct.category})
                  </option>
                ))}
              </select>
            </div>

            {selectedTypeId && (
              <form onSubmit={handleSubmitRequest}>
                {questions.filter(isQuestionVisible).map((q) => (
                  <div key={q.id} className="mb-3 p-2 border bg-light">
                    <label className="form-label fw-semibold">
                      {q.order}. {q.question_text} {q.is_required && <span className="text-danger">*</span>}
                    </label>

                    {q.answer_type === "yes_no" && (
                      <div className="d-flex gap-3">
                        {["Yes", "No"].map((opt) => (
                          <label key={opt} className="form-check-label">
                            <input
                              type="radio"
                              className="form-check-input me-1"
                              name={`q_${q.id}`}
                              value={opt}
                              checked={answers[q.id] === opt}
                              onChange={(e) => updateAnswer(q.id, e.target.value)}
                              required={q.is_required}
                            />
                            {opt}
                          </label>
                        ))}
                      </div>
                    )}

                    {q.answer_type === "mcq" && (
                      <select
                        className="form-select"
                        value={answers[q.id] || ""}
                        onChange={(e) => setAnswers({ ...answers, [q.id]: e.target.value })}
                        required={q.is_required}
                      >
                        <option value="">-- Select --</option>
                        {(q.options_json || []).map((opt: string) => (
                          <option key={opt} value={opt}>
                            {opt}
                          </option>
                        ))}
                      </select>
                    )}

                    {(q.answer_type === "text" || q.answer_type === "date") && (
                      <input
                        type={q.answer_type === "date" ? "date" : "text"}
                        className="form-control"
                        value={answers[q.id] || ""}
                        onChange={(e) => setAnswers({ ...answers, [q.id]: e.target.value })}
                        required={q.is_required}
                      />
                    )}
                  </div>
                ))}

                <div className="mb-3">
                  <label className="form-label">Supporting Document (Optional PDF/PNG/JPG)</label>
                  <input
                    type="file"
                    className="form-control"
                    accept=".pdf,.png,.jpg,.jpeg"
                    onChange={(e) => setAttachmentFile(e.target.files?.[0] || null)}
                  />
                </div>

                <button type="submit" className="btn sis-btn sis-btn-primary">
                  Submit Request
                </button>
              </form>
            )}
          </div>
        </div>
      )}

      {activeNav === "requests" && (
        <>
          {resubmitReq && (
            <div className="sis-box">
              <div className="sis-box-header">
                <span>Update Request {resubmitReq.reference_number}</span>
              </div>
              <div className="sis-box-body">
                <p className="text-danger mb-2">
                  Faculty Comment: {resubmitReq.faculty_comments}
                </p>
                <form onSubmit={handleResubmit}>
                  {resubmitAnswers.map((a, idx) => (
                    <div key={idx} className="mb-2">
                      <label className="form-label fw-semibold">{a.question_text}</label>
                      <input
                        type="text"
                        className="form-control"
                        value={a.answer || ""}
                        onChange={(e) => {
                          const next = [...resubmitAnswers];
                          next[idx] = { ...next[idx], answer: e.target.value };
                          setResubmitAnswers(next);
                        }}
                      />
                    </div>
                  ))}
                  <div className="d-flex gap-2">
                    <button type="submit" className="btn sis-btn sis-btn-primary">
                      Resubmit Request
                    </button>
                    <button
                      type="button"
                      className="btn sis-btn btn-secondary"
                      onClick={() => setResubmitReq(null)}
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              </div>
            </div>
          )}
          <DataTable
            title="Certificate Requests"
            rows={requests}
            columns={reqColumns}
            rowKey={(r) => r.id}
          />
        </>
      )}

      {activeNav === "issued" && (
        <DataTable
          title="Issued Certificates"
          rows={issuedRows}
          columns={[
            { key: "cert_no", header: "Certificate Number", render: (r) => r.issued_certificate?.certificate_number },
            { key: "type", header: "Certificate Type", render: (r) => r.certificate_type_name },
            { key: "issued_at", header: "Issued Date", render: (r) => r.issued_certificate?.issued_at?.slice(0, 10) },
            {
              key: "download",
              header: "Download",
              render: (r) => (
                <a
                  className="btn btn-sm sis-btn sis-btn-success"
                  href={`/api/certificates/${r.issued_certificate.id}/download/`}
                >
                  Download PDF
                </a>
              ),
            },
          ]}
          rowKey={(r) => r.id}
        />
      )}

      {activeNav === "account" && (
        <div className="sis-box">
          <div className="sis-box-header">
            <span>Change Password</span>
          </div>
          <div className="sis-box-body" style={{ maxWidth: 440 }}>
            {pwMsg && <div className="alert alert-info rounded-0 py-2">{pwMsg}</div>}
            <form
              onSubmit={async (e) => {
                e.preventDefault();
                try {
                  const res = await apiRequest<{ detail: string }>("/api/auth/change-password/", {
                    method: "POST",
                    body: JSON.stringify({ current_password: curPw, new_password: newPw }),
                  });
                  setPwMsg(res.detail);
                  setCurPw("");
                  setNewPw("");
                } catch (err: any) {
                  setPwMsg(err.message);
                }
              }}
            >
              <div className="mb-2">
                <label className="form-label">Current Password</label>
                <input type="password" className="form-control" value={curPw} onChange={(e) => setCurPw(e.target.value)} required />
              </div>
              <div className="mb-3">
                <label className="form-label">New Password</label>
                <input type="password" className="form-control" value={newPw} onChange={(e) => setNewPw(e.target.value)} required />
              </div>
              <button type="submit" className="btn sis-btn sis-btn-primary">
                Update Password
              </button>
            </form>
          </div>
        </div>
      )}
    </PortalShell>
  );
};
