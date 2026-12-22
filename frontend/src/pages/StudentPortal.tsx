import React, { useCallback, useRef, useState } from "react";
import { apiRequest, PortalUser, withPortalParam } from "../api/client";
import { ColumnDef, DataTable } from "../components/DataTable";
import { NavItem, PortalShell } from "../components/PortalShell";
import { CmsInlineSpinner, CmsTopProgress } from "../components/CmsLoader";
import { usePortalSync } from "../hooks/usePortalSync";

interface StudentPortalProps {
  user: PortalUser;
  onLogout: () => void;
}

const STUDENT_NAV: NavItem[] = [
  { key: "dashboard", label: "Dashboard", icon: "◔" },
  { key: "apply", label: "Apply for Certificate", icon: "✎" },
  { key: "requests", label: "Certificate Requests", icon: "☰" },
  { key: "issued", label: "Issued Certificates", icon: "✓" },
  { key: "account", label: "Account & Notices", icon: "⚑" },
];

export const StudentPortal: React.FC<StudentPortalProps> = ({ user, onLogout }) => {
  const [profile, setProfile] = useState<any>(null);
  const [notifications, setNotifications] = useState<any[]>([]);
  const [certTypes, setCertTypes] = useState<any[]>([]);
  const [requests, setRequests] = useState<any[]>([]);

  // Application form state
  const [selectedTypeId, setSelectedTypeId] = useState<string>("");
  const [questions, setQuestions] = useState<any[]>([]);
  const [questionVersionLoaded, setQuestionVersionLoaded] = useState<number | null>(null);
  const [questionsLoading, setQuestionsLoading] = useState(false);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [attachmentFile, setAttachmentFile] = useState<File | null>(null);
  const [submitMsg, setSubmitMsg] = useState("");
  const [submitErr, setSubmitErr] = useState("");

  const selectedTypeIdRef = useRef<string>("");
  selectedTypeIdRef.current = selectedTypeId;
  const questionsRef = useRef<any[]>([]);
  questionsRef.current = questions;
  const typeReqSeqRef = useRef<number>(0);

  // Resubmission state
  const [resubmitReq, setResubmitReq] = useState<any>(null);
  const [resubmitAnswers, setResubmitAnswers] = useState<any[]>([]);
  const [loadingPage, setLoadingPage] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [pageErr, setPageErr] = useState("");

  const applyLoadedQuestions = useCallback((typeId: string, res: any, preserveTypedAnswers: boolean) => {
    const nextQuestions = res?.questions || [];
    const nextVersion = res?.certificate_type?.question_version ?? null;
    setQuestions(nextQuestions);
    setQuestionVersionLoaded(nextVersion);
    if (!preserveTypedAnswers) {
      return;
    }
    setAnswers((prev) => {
      const merged: Record<string, string> = {};
      for (const nq of nextQuestions) {
        if (prev[nq.id] !== undefined) {
          merged[nq.id] = prev[nq.id];
          continue;
        }
        const matchedPrev = questionsRef.current.find(
          (oq) => oq.order === nq.order && oq.question_text === nq.question_text && prev[oq.id] !== undefined
        );
        if (matchedPrev) {
          merged[nq.id] = prev[matchedPrev.id];
        }
      }
      setDraftsByType((dPrev) => ({ ...dPrev, [typeId]: merged }));
      return merged;
    });
  }, []);

  const syncStudentData = useCallback(async (tab: string, signal?: AbortSignal, silent = false) => {
    if (!silent) setLoadingPage(true);
    setPageErr("");
    try {
      const needProfile = tab === "dashboard" || tab === "account";
      const needTypes = tab === "dashboard" || tab === "apply" || silent;
      const needNotifs = tab === "dashboard" || tab === "account";
      const activeTypeId = selectedTypeIdRef.current;
      const needQuestions = Boolean(activeTypeId) && (tab === "apply" || silent);
      const reqOpts = { signal, silentBackground: silent };

      const [prof, notifs, cts, reqs, qRes] = await Promise.all([
        needProfile || !profile ? apiRequest("/api/student/profile/", reqOpts) : Promise.resolve(null),
        needNotifs || !notifications.length ? apiRequest("/api/notifications/", reqOpts) : Promise.resolve(null),
        needTypes || !certTypes.length ? apiRequest("/api/student/certificate-types/", reqOpts) : Promise.resolve(null),
        apiRequest("/api/student/requests/", reqOpts),
        needQuestions
          ? apiRequest(`/api/student/certificate-types/${activeTypeId}/questions/`, reqOpts).catch(() => null)
          : Promise.resolve(null),
      ]);
      if (prof) setProfile(prof);
      if (notifs) setNotifications(notifs.results || []);
      if (cts) setCertTypes(cts.results || []);
      setRequests(reqs.results || []);
      if (qRes && activeTypeId && selectedTypeIdRef.current === activeTypeId) {
        applyLoadedQuestions(activeTypeId, qRes, true);
      }
    } catch (err: any) {
      if (!err?.isAborted) {
        setPageErr(err.message || "Unable to load student portal data.");
      }
      throw err;
    } finally {
      if (!silent) setLoadingPage(false);
    }
  }, [profile, notifications.length, certTypes.length, applyLoadedQuestions]);

  const { activeNav, setActiveNav, lastSyncedAt, refreshNow } = usePortalSync(
    STUDENT_NAV.map((n) => n.key),
    "dashboard",
    syncStudentData
  );

  const [draftsByType, setDraftsByType] = useState<Record<string, Record<string, string>>>({});

  const loadAll = () => refreshNow(false).catch(() => {});

  const loadQuestionsForType = async (typeId: string, preserveAnswers = false) => {
    const seq = ++typeReqSeqRef.current;
    setSelectedTypeId(typeId);
    selectedTypeIdRef.current = typeId;
    if (!preserveAnswers) {
      setAnswers(typeId ? draftsByType[typeId] || {} : {});
      setSubmitErr("");
      setSubmitMsg("");
    }
    if (!typeId) {
      setQuestions([]);
      setQuestionVersionLoaded(null);
      return;
    }
    setQuestionsLoading(true);
    setLoadingPage(true);
    try {
      const res = await apiRequest(`/api/student/certificate-types/${typeId}/questions/`);
      if (seq !== typeReqSeqRef.current || selectedTypeIdRef.current !== typeId) {
        return;
      }
      applyLoadedQuestions(typeId, res, preserveAnswers);
    } catch (err: any) {
      if (seq === typeReqSeqRef.current) {
        setSubmitErr(err.message || "Failed to load application questions.");
      }
    } finally {
      if (seq === typeReqSeqRef.current) {
        setQuestionsLoading(false);
        setLoadingPage(false);
      }
    }
  };

  const updateAnswer = (qid: string, val: string) => {
    setAnswers((prev) => {
      const next = { ...prev, [qid]: val };
      if (selectedTypeId) {
        setDraftsByType((dPrev) => ({ ...dPrev, [selectedTypeId]: next }));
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
    if (submitting) return;
    setSubmitErr("");
    setSubmitMsg("");
    if (attachmentFile) {
      const ext = attachmentFile.name.split(".").pop()?.toLowerCase() || "";
      if (!["pdf", "png", "jpg", "jpeg"].includes(ext)) {
        setSubmitErr("Unsupported attachment format. Only PDF, PNG, or JPG files are allowed.");
        return;
      }
      if (attachmentFile.size > 5 * 1024 * 1024) {
        setSubmitErr("Attachment exceeds the 5 MB size limit.");
        return;
      }
    }
    setSubmitting(true);
    try {
      const payloadAnswers = questions
        .filter((q) => isQuestionVisible(q))
        .map((q) => ({
          question_id: q.id,
          order: q.order,
          question_text: q.question_text,
          answer: answers[q.id] || "",
        }));

      const payloadBody: Record<string, any> = {
        certificate_type_id: selectedTypeId,
        answers: payloadAnswers,
      };
      if (questionVersionLoaded !== null) {
        payloadBody.question_version = questionVersionLoaded;
      }
      const res = await apiRequest<{ request: any }>("/api/student/requests/", {
        method: "POST",
        body: JSON.stringify(payloadBody),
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
        setDraftsByType((prev) => {
          const copy = { ...prev };
          delete copy[selectedTypeId];
          return copy;
        });
      }
      setSelectedTypeId("");
      selectedTypeIdRef.current = "";
      setQuestions([]);
      setQuestionVersionLoaded(null);
      setAnswers({});
      setAttachmentFile(null);
      await loadAll();
    } catch (err: any) {
      if (
        selectedTypeId &&
        (err?.data?.code === "questions_updated" || questionsRef.current.length === 0)
      ) {
        await loadQuestionsForType(selectedTypeId, true);
        setSubmitErr(
          err?.data?.code === "questions_updated"
            ? err.message
            : `${err.message || "Application questions needed refreshing."} Latest questions are loaded below — please complete them and submit.`
        );
      } else {
        setSubmitErr(err.message || "Submission failed.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const handleResubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!resubmitReq || submitting) return;
    setSubmitting(true);
    setPageErr("");
    try {
      await apiRequest(`/api/student/requests/${resubmitReq.id}/resubmit/`, {
        method: "POST",
        body: JSON.stringify({ answers: resubmitAnswers }),
      });
      setResubmitReq(null);
      await loadAll();
    } catch (err: any) {
      setPageErr(err.message || "Resubmission failed.");
    } finally {
      setSubmitting(false);
    }
  };

  const statusBadgeClass = (st: string) => {
    if (st === "ISSUED") return "cms-status-issued";
    if (st === "APPROVED" || st === "ADMIN_APPROVED" || st === "FACULTY_APPROVED") return "cms-status-approved";
    if (st === "REJECTED" || st === "REVOKED") return "cms-status-rejected";
    if (st === "ADDITIONAL_INFO_REQUIRED" || st === "UNDER_REVIEW" || st === "PENDING_ADMIN_APPROVAL") return "cms-status-review";
    return "cms-status-submitted";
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
        <span className={`cms-status-pill ${statusBadgeClass(r.status)}`}>{r.status_label}</span>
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
              className="btn btn-sm cms-btn cms-btn-warning"
              onClick={() => {
                setResubmitReq(r);
                setResubmitAnswers(r.answers_json || []);
              }}
            >
              Update & Resubmit
            </button>
          )}
          {r.issued_certificate && !r.issued_certificate.is_revoked && r.status === "ISSUED" && (
            r.issued_certificate.student_download_enabled ? (
              <a
                className="btn btn-sm cms-btn cms-btn-success"
                href={withPortalParam(`/api/certificates/${r.issued_certificate.id}/download/`)}
              >
                Download PDF
              </a>
            ) : (
              <span
                className="badge bg-secondary rounded-0"
                title="Downloading this certificate has not been enabled yet by your faculty or administrator."
              >
                Student Download: Disabled
              </span>
            )
          )}
          {r.issued_certificate?.is_revoked && (
            <span className="badge bg-danger rounded-0">Revoked</span>
          )}
        </div>
      ),
    },
  ];

  const issuedRows = requests.filter((r) => r.issued_certificate && !r.issued_certificate.is_revoked && r.status === "ISSUED");

  return (
    <PortalShell
      user={user}
      navItems={STUDENT_NAV}
      activeKey={activeNav}
      onSelectNav={setActiveNav}
      onLogout={onLogout}
      unreadNotifications={notifications.filter((n) => !n.is_read).length}
      lastSyncedAt={lastSyncedAt}
    >
      <CmsTopProgress active={loadingPage || submitting} />
      {pageErr && (
        <div className="alert alert-danger rounded-0 py-2 d-flex flex-wrap justify-content-between align-items-center gap-2">
          <span>{pageErr}</span>
          <button type="button" className="btn btn-sm btn-outline-danger cms-btn" onClick={loadAll}>
            Retry
          </button>
        </div>
      )}
      {activeNav === "dashboard" && (
        <>
          <div className="cms-box">
            <div className="cms-box-header">
              <span>Notifications</span>
            </div>
            <div className="cms-green-strip">
              {notifications.length > 0
                ? `${notifications[0].title}: ${notifications[0].message}`
                : "No new certificate notifications."}
            </div>
          </div>

          <div className="row g-3">
            <div className="col-12 col-lg-6">
              <div className="cms-box">
                <div className="cms-box-header">
                  <span>Personal Details</span>
                </div>
                <div className="cms-box-body p-2">
                  <table className="cms-kv-table">
                    <tbody>
                      <tr>
                        <td className="cms-kv-label">Register Number</td>
                        <td>{profile?.registration_number || user.registration_number}</td>
                      </tr>
                      <tr>
                        <td className="cms-kv-label">Name of the Student</td>
                        <td>{profile?.full_name || user.full_name}</td>
                      </tr>
                      <tr>
                        <td className="cms-kv-label">Department</td>
                        <td>{profile?.department || user.department || "-"}</td>
                      </tr>
                      <tr>
                        <td className="cms-kv-label">Email</td>
                        <td>{profile?.email || user.email || "-"}</td>
                      </tr>
                      {(profile?.fields || [])
                        .filter(
                          (f: any) =>
                            !["STUDENT_NAME", "REGISTER_NUMBER", "DEPARTMENT", "STUDENT_EMAIL"].includes(f.key)
                        )
                        .map((f: any) => (
                          <tr key={f.key}>
                            <td className="cms-kv-label">{f.label}</td>
                            <td>{f.value || "-"}</td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>

            <div className="col-12 col-lg-6">
              <div className="cms-box">
                <div className="cms-box-header">
                  <span>Certificate Summary</span>
                </div>
                <div className="cms-box-body p-2">
                  <table className="cms-kv-table">
                    <tbody>
                      <tr>
                        <td className="cms-kv-label">Available Certificate Types</td>
                        <td>{certTypes.length}</td>
                      </tr>
                      <tr>
                        <td className="cms-kv-label">Total Submitted Requests</td>
                        <td>{requests.length}</td>
                      </tr>
                      <tr>
                        <td className="cms-kv-label">Pending Review</td>
                        <td>
                          {requests.filter((r) => r.status === "SUBMITTED" || r.status === "UNDER_REVIEW").length}
                        </td>
                      </tr>
                      <tr>
                        <td className="cms-kv-label">Issued Certificates</td>
                        <td>{issuedRows.length}</td>
                      </tr>
                    </tbody>
                  </table>
                  <div className="mt-2 d-flex gap-2 flex-wrap">
                    <button
                      type="button"
                      className="btn cms-btn cms-btn-primary"
                      onClick={() => setActiveNav("apply")}
                    >
                      Apply for Certificate
                    </button>
                    <button
                      type="button"
                      className="btn cms-btn btn-outline-secondary"
                      onClick={() => setActiveNav("requests")}
                    >
                      View Request Status
                    </button>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <div className="cms-box">
            <div className="cms-box-header cyan">
              <span>Student Notifications</span>
            </div>
            <div className="cms-box-body">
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
        <div className="cms-box">
          <div className="cms-box-header">
            <span>Apply for Certificate</span>
          </div>
          <div className="cms-box-body">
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
                {questionsLoading && (
                  <div className="mb-3 text-muted">
                    <CmsInlineSpinner label="Loading application questions..." />
                  </div>
                )}
                {questions.filter(isQuestionVisible).map((q) => (
                  <div key={q.id} className="mb-3 p-2 border bg-light">
                    <label className="form-label fw-semibold">
                      {q.order}. {q.question_text} {q.is_required && <span className="text-danger">*</span>}
                    </label>
                    {q.help_text && <div className="small text-muted mb-1">{q.help_text}</div>}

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
                        onChange={(e) => updateAnswer(q.id, e.target.value)}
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

                    {(q.answer_type === "text" ||
                      q.answer_type === "number" ||
                      q.answer_type === "email" ||
                      q.answer_type === "date") && (
                      <input
                        type={q.answer_type}
                        className="form-control"
                        placeholder={q.validation_rules_json?.placeholder || ""}
                        minLength={q.validation_rules_json?.min_length ? Number(q.validation_rules_json.min_length) : undefined}
                        maxLength={q.validation_rules_json?.max_length ? Number(q.validation_rules_json.max_length) : undefined}
                        min={q.validation_rules_json?.min_value || undefined}
                        max={q.validation_rules_json?.max_value || undefined}
                        pattern={q.validation_rules_json?.pattern || undefined}
                        value={answers[q.id] || ""}
                        onChange={(e) => updateAnswer(q.id, e.target.value)}
                        required={q.is_required}
                      />
                    )}
                    {q.answer_type === "file_upload" && (
                      <input
                        type="text"
                        className="form-control"
                        placeholder="Brief label/note for supporting document uploaded below"
                        value={answers[q.id] || ""}
                        onChange={(e) => updateAnswer(q.id, e.target.value)}
                        required={q.is_required}
                      />
                    )}
                    {!["yes_no", "mcq", "text", "number", "email", "date", "file_upload"].includes(q.answer_type) && (
                      <input
                        type="text"
                        className="form-control"
                        value={answers[q.id] || ""}
                        onChange={(e) => updateAnswer(q.id, e.target.value)}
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

                <button type="submit" className="btn cms-btn cms-btn-primary" disabled={submitting || questionsLoading}>
                  {submitting ? <CmsInlineSpinner label="Submitting..." /> : "Submit Request"}
                </button>
              </form>
            )}
          </div>
        </div>
      )}

      {activeNav === "requests" && (
        <>
          {resubmitReq && (
            <div className="cms-box">
              <div className="cms-box-header">
                <span>Update Request {resubmitReq.reference_number}</span>
              </div>
              <div className="cms-box-body">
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
                    <button type="submit" className="btn cms-btn cms-btn-primary" disabled={submitting}>
                      {submitting ? "Resubmitting..." : "Resubmit Request"}
                    </button>
                    <button
                      type="button"
                      className="btn cms-btn btn-secondary"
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
              header: "Download Status",
              render: (r) =>
                r.issued_certificate?.student_download_enabled ? (
                  <div>
                    <span className="cms-badge cms-badge-ok me-2">Student Download: Enabled</span>
                    <a
                      className="btn btn-sm cms-btn cms-btn-success"
                      href={withPortalParam(`/api/certificates/${r.issued_certificate.id}/download/`)}
                    >
                      Download PDF
                    </a>
                  </div>
                ) : (
                  <div>
                    <span className="cms-badge cms-badge-warn">Student Download: Disabled</span>
                    <div className="small text-muted mt-1">
                      Certificate generated. Self-download is currently disabled; wait for faculty or administrator to enable download access.
                    </div>
                  </div>
                ),
            },
          ]}
          rowKey={(r) => r.id}
        />
      )}

      {activeNav === "account" && (
        <div className="cms-box">
          <div className="cms-box-header">
            <span>Student Account & Notifications</span>
          </div>
          <div className="cms-box-body">
            <p className="small text-muted mb-2">
              Your identity and academic attributes are synchronized directly from institutional Master Data.
            </p>
            {profile?.master_record_found === false && (
              <div className="alert alert-warning rounded-0 py-2">
                Active Master Data record not found or archived. Contact Administration to update institutional records.
              </div>
            )}
            <table className="cms-kv-table mb-3">
              <tbody>
                <tr><td className="cms-kv-label">Register Number</td><td>{profile?.registration_number || user.registration_number}</td></tr>
                <tr><td className="cms-kv-label">Full Name</td><td>{profile?.full_name || "—"}</td></tr>
                <tr><td className="cms-kv-label">Department</td><td>{profile?.department || "—"}</td></tr>
                {profile?.batch_label && <tr><td className="cms-kv-label">Batch</td><td>{profile.batch_label}</td></tr>}
                {profile?.graduation_year && <tr><td className="cms-kv-label">Graduation Year</td><td>{profile.graduation_year}</td></tr>}
              </tbody>
            </table>
            <h6 className="fw-bold border-bottom pb-1">Recent Notifications</h6>
            {notifications.length === 0 ? (
              <div className="small text-muted">No notifications.</div>
            ) : (
              <ul className="small mb-0 ps-3">
                {notifications.map((n: any) => (
                  <li key={n.id}><strong>{n.title}:</strong> {n.message}</li>
                ))}
              </ul>
            )}
          </div>
        </div>
      )}
    </PortalShell>
  );
};
