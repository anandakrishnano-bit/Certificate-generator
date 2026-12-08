import React, { useEffect, useState } from "react";
import { apiRequest, PortalUser } from "../api/client";
import { DataTable } from "../components/DataTable";
import { NavItem, PortalShell } from "../components/PortalShell";

interface AdminPortalProps {
  user: PortalUser;
  onLogout: () => void;
}

const ADMIN_NAV: NavItem[] = [
  { key: "dashboard", label: "Dashboard", icon: "◔" },
  { key: "users", label: "User & Permission Management", icon: "♟" },
  { key: "excel", label: "Master Excel Database", icon: "⊞" },
  { key: "fields", label: "Certificate Fields", icon: "≡" },
  { key: "types", label: "Certificate Types & Events", icon: "▣" },
  { key: "templates", label: "PDF Templates", icon: "▤" },
  { key: "audit", label: "Audit Logs", icon: "⚑" },
];

export const AdminPortal: React.FC<AdminPortalProps> = ({ user, onLogout }) => {
  const [activeNav, setActiveNav] = useState("dashboard");
  const [dash, setDash] = useState<any>({});
  const [users, setUsers] = useState<any[]>([]);
  const [workbooks, setWorkbooks] = useState<any[]>([]);
  const [fields, setFields] = useState<any[]>([]);
  const [categories, setCategories] = useState<any[]>([]);
  const [events, setEvents] = useState<any[]>([]);
  const [certTypes, setCertTypes] = useState<any[]>([]);
  const [templates, setTemplates] = useState<any[]>([]);
  const [auditLogs, setAuditLogs] = useState<any[]>([]);

  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  // Create user state
  const [newUser, setNewUser] = useState({
    username: "",
    registration_number: "",
    full_name: "",
    department: "CSE",
    email: "",
    role: "STUDENT",
    password: "",
  });

  // Excel upload
  const [excelFile, setExcelFile] = useState<File | null>(null);
  const [importSummary, setImportSummary] = useState<any>(null);

  // New Certificate Field
  const [newField, setNewField] = useState({ key: "", label: "", category_id: "", data_type: "text", source_column: "" });

  // New Event & Cert Type
  const [newEventName, setNewEventName] = useState("");
  const [newTypeName, setNewTypeName] = useState("");
  const [newTypeTemplateId, setNewTypeTemplateId] = useState("");
  const [newTypeEventId, setNewTypeEventId] = useState("");
  const [numPrefix, setNumPrefix] = useState("KARE");
  const [numDept, setNumDept] = useState("CSE");
  const [numCode, setNumCode] = useState("Event");
  const [numYear, setNumYear] = useState("2026");
  const [numSpaced, setNumSpaced] = useState(false);
  const [qTypeId, setQTypeId] = useState("");
  const [qText, setQText] = useState("");
  const [qAnswerType, setQAnswerType] = useState("yes_no");
  const [qDraftList, setQDraftList] = useState<any[]>([]);
  const [tplFile, setTplFile] = useState<File | null>(null);
  const [editingTpl, setEditingTpl] = useState<any>(null);
  const [previewValues, setPreviewValues] = useState<Record<string, string>>({
    STUDENT_NAME: "Aarav Sharma",
    REGISTER_NUMBER: "9925009002",
    DEPARTMENT: "Computer Science and Engineering",
    COURSE_NAME: "Applied Machine Learning",
    EVENT_NAME: "Smartlink Technical Workshop",
    EVENT_DATE: "2026-12-08",
    CERTIFICATE_NUMBER: "KARE/CSE/Smartlink/2026 017",
  });
  const [previewResult, setPreviewResult] = useState<any>(null);

  const loadAll = async () => {
    const [d, u, w, f, c, e, ct, t, a] = await Promise.all([
      apiRequest("/api/admin/dashboard/"),
      apiRequest("/api/admin/users/"),
      apiRequest("/api/admin/workbooks/"),
      apiRequest("/api/admin/fields/"),
      apiRequest("/api/admin/field-categories/"),
      apiRequest("/api/admin/events/"),
      apiRequest("/api/admin/certificate-types/"),
      apiRequest("/api/admin/templates/"),
      apiRequest("/api/admin/audit-logs/"),
    ]);
    setDash(d);
    setUsers(u.results || []);
    setWorkbooks(w.results || []);
    setFields(f.results || []);
    setCategories(c.results || []);
    setEvents(e.results || []);
    setCertTypes(ct.results || []);
    setTemplates(t.results || []);
    setAuditLogs(a.results || []);
  };

  useEffect(() => {
    loadAll().catch((e) => setErr(e.message));
  }, []);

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
    await apiRequest(`/api/admin/fields/${f.id}/`, {
      method: "PATCH",
      body: JSON.stringify({ [prop]: !f[prop] }),
    });
    await loadAll();
  };

  const toggleFacultyPerm = async (u: any, perm: string) => {
    const cur = u.faculty_permissions || {};
    await apiRequest(`/api/admin/users/${u.id}/permissions/`, {
      method: "PUT",
      body: JSON.stringify({ [perm]: !cur[perm] }),
    });
    await loadAll();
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
    >
      {err && <div className="alert alert-danger rounded-0 py-2">{err}</div>}
      {msg && <div className="alert alert-success rounded-0 py-2">{msg}</div>}

      {activeNav === "dashboard" && (
        <div className="row g-3">
          <div className="col-md-5">
            <div className="sis-box">
              <div className="sis-box-header">
                <span>System Summary</span>
              </div>
              <div className="sis-box-body p-2">
                <table className="sis-kv-table">
                  <tbody>
                    <tr><td className="sis-kv-label">Total Students</td><td>{dash.total_students ?? 0}</td></tr>
                    <tr><td className="sis-kv-label">Total Faculty</td><td>{dash.total_faculty ?? 0}</td></tr>
                    <tr><td className="sis-kv-label">Active Certificate Types</td><td>{dash.active_certificate_types ?? 0}</td></tr>
                    <tr><td className="sis-kv-label">Pending Requests</td><td>{dash.pending_requests ?? 0}</td></tr>
                    <tr><td className="sis-kv-label">Approved Requests</td><td>{dash.approved_requests ?? 0}</td></tr>
                    <tr><td className="sis-kv-label">Rejected Requests</td><td>{dash.rejected_requests ?? 0}</td></tr>
                    <tr><td className="sis-kv-label">Certificates Issued</td><td>{dash.certificates_issued ?? 0}</td></tr>
                  </tbody>
                </table>
              </div>
            </div>
          </div>

          <div className="col-md-7">
            <DataTable<any>
              title="Recent Administrative Activity"
              rows={dash.recent_activity || []}
              rowKey={(r) => r.id}
              columns={[
                { key: "timestamp", header: "Time", render: (r) => r.timestamp?.slice(0, 19).replace("T", " ") },
                { key: "actor", header: "User", render: (r) => `${r.actor || "-"} (${r.role || "-"})` },
                { key: "action", header: "Action", render: (r) => r.action },
                { key: "success", header: "Result", render: (r) => (r.success ? "OK" : "Denied") },
              ]}
            />
          </div>
        </div>
      )}

      {activeNav === "users" && (
        <>
          <div className="sis-box">
            <div className="sis-box-header">
              <span>Create Account</span>
            </div>
            <div className="sis-box-body">
              <form
                className="row g-2"
                onSubmit={async (e) => {
                  e.preventDefault();
                  setErr("");
                  setMsg("");
                  try {
                    const res = await apiRequest<any>("/api/admin/users/", {
                      method: "POST",
                      body: JSON.stringify(newUser),
                    });
                    setMsg(
                      `Created ${res.user.role} account '${res.user.username}'.` +
                        (res.one_time_password ? ` One-time password: ${res.one_time_password}` : "")
                    );
                    await loadAll();
                  } catch (ex: any) {
                    setErr(ex.message);
                  }
                }}
              >
                <div className="col-md-2">
                  <select className="form-select" value={newUser.role} onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}>
                    <option value="STUDENT">Student</option>
                    <option value="FACULTY">Faculty</option>
                    <option value="ADMIN">Administrator</option>
                  </select>
                </div>
                <div className="col-md-2">
                  <input className="form-control" placeholder="Reg No / Username" value={newUser.registration_number} onChange={(e) => setNewUser({ ...newUser, registration_number: e.target.value, username: e.target.value })} required />
                </div>
                <div className="col-md-2">
                  <input className="form-control" placeholder="Full Name" value={newUser.full_name} onChange={(e) => setNewUser({ ...newUser, full_name: e.target.value })} required />
                </div>
                <div className="col-md-2">
                  <input className="form-control" placeholder="Department" value={newUser.department} onChange={(e) => setNewUser({ ...newUser, department: e.target.value })} />
                </div>
                <div className="col-md-2">
                  <input type="password" className="form-control" placeholder="Password (min 8)" value={newUser.password} onChange={(e) => setNewUser({ ...newUser, password: e.target.value })} />
                </div>
                <div className="col-md-2">
                  <button type="submit" className="btn sis-btn sis-btn-primary w-100">Create User</button>
                </div>
              </form>
            </div>
          </div>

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
                          ["can_export_records", "Export"],
                        ] as const
                      ).map(([pkey, lbl]) => (
                        <button
                          key={pkey}
                          type="button"
                          className={`btn btn-sm sis-btn ${
                            u.faculty_permissions?.[pkey] ? "sis-btn-success" : "btn-outline-secondary"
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
                header: "Account Status",
                render: (u) => (
                  <button
                    type="button"
                    className={`btn btn-sm sis-btn ${u.is_suspended ? "sis-btn-danger" : "sis-btn-success"}`}
                    onClick={async () => {
                      await apiRequest(`/api/admin/users/${u.id}/`, {
                        method: "PATCH",
                        body: JSON.stringify({ is_suspended: !u.is_suspended }),
                      });
                      await loadAll();
                    }}
                  >
                    {u.is_suspended ? "Suspended" : "Active"}
                  </button>
                ),
              },
            ]}
          />
        </>
      )}

      {activeNav === "excel" && (
        <>
          <div className="sis-box">
            <div className="sis-box-header">
              <span>Upload Encrypted Master Excel Workbook (.xlsx / .xlsm)</span>
              <a className="btn btn-sm btn-light sis-btn" href="/api/admin/export-records/">
                Export Records (.xlsx)
              </a>
            </div>
            <div className="sis-box-body">
              <form className="d-flex gap-2 align-items-center" onSubmit={handleUploadExcel}>
                <input
                  type="file"
                  className="form-control"
                  accept=".xlsx,.xlsm"
                  onChange={(e) => setExcelFile(e.target.files?.[0] || null)}
                  required
                />
                <button type="submit" className="btn sis-btn sis-btn-primary">
                  Upload & Discover Fields
                </button>
              </form>

              {importSummary && (
                <div className="mt-3 p-2 border bg-light">
                  <strong>Import Summary ({importSummary.sheet_name}):</strong>{" "}
                  Total: {importSummary.total_rows} | Valid: {importSummary.valid_rows} | Duplicates: {importSummary.duplicate_rows} | Missing Fields: {importSummary.missing_field_rows}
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

          <DataTable
            title="Master Workbook Import History"
            rows={workbooks}
            rowKey={(w) => w.id}
            columns={[
              { key: "original_filename", header: "Workbook", render: (w) => w.original_filename },
              { key: "selected_sheet", header: "Worksheet", render: (w) => w.selected_sheet },
              { key: "total_rows", header: "Total Rows", render: (w) => w.total_rows },
              { key: "valid_rows", header: "Valid Rows", render: (w) => w.valid_rows },
              { key: "duplicate_rows", header: "Duplicates", render: (w) => w.duplicate_rows },
              { key: "uploaded_at", header: "Uploaded At", render: (w) => w.uploaded_at?.slice(0, 19).replace("T", " ") },
            ]}
          />
        </>
      )}

      {activeNav === "fields" && (
        <>
          <div className="sis-box">
            <div className="sis-box-header">
              <span>Add Custom Certificate Field</span>
            </div>
            <div className="sis-box-body">
              <form
                className="row g-2"
                onSubmit={async (e) => {
                  e.preventDefault();
                  await apiRequest("/api/admin/fields/", {
                    method: "POST",
                    body: JSON.stringify(newField),
                  });
                  setNewField({ key: "", label: "", category_id: "", data_type: "text", source_column: "" });
                  await loadAll();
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
                  <button type="submit" className="btn sis-btn sis-btn-primary w-100">Add Field</button>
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
                key: "vis",
                header: "Role Access & Certificate Use",
                render: (f) => (
                  <div className="d-flex gap-1">
                    <button type="button" className={`btn btn-sm sis-btn ${f.visible_to_student ? "sis-btn-success" : "btn-outline-secondary"}`} onClick={() => toggleFieldBool(f, "visible_to_student")}>Student</button>
                    <button type="button" className={`btn btn-sm sis-btn ${f.visible_to_faculty ? "sis-btn-success" : "btn-outline-secondary"}`} onClick={() => toggleFieldBool(f, "visible_to_faculty")}>Faculty</button>
                    <button type="button" className={`btn btn-sm sis-btn ${f.usable_in_certificate ? "sis-btn-primary" : "btn-outline-secondary"}`} onClick={() => toggleFieldBool(f, "usable_in_certificate")}>PDF</button>
                    <button type="button" className={`btn btn-sm sis-btn ${f.exportable ? "sis-btn-primary" : "btn-outline-secondary"}`} onClick={() => toggleFieldBool(f, "exportable")}>Export</button>
                  </div>
                ),
              },
            ]}
          />
        </>
      )}

      {activeNav === "types" && (
        <div className="row g-3">
          <div className="col-md-5">
            <div className="sis-box">
              <div className="sis-box-header"><span>Create Event</span></div>
              <div className="sis-box-body">
                <form className="d-flex gap-2" onSubmit={async (e) => {
                  e.preventDefault();
                  await apiRequest("/api/admin/events/", { method: "POST", body: JSON.stringify({ name: newEventName, department: "CSE" }) });
                  setNewEventName("");
                  await loadAll();
                }}>
                  <input className="form-control" placeholder="Event Name" value={newEventName} onChange={(e) => setNewEventName(e.target.value)} required />
                  <button type="submit" className="btn sis-btn sis-btn-primary">Create</button>
                </form>
              </div>
            </div>

            <div className="sis-box">
              <div className="sis-box-header"><span>Create Certificate Type</span></div>
              <div className="sis-box-body">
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
                  <button type="submit" className="btn sis-btn sis-btn-primary">Save Certificate Type</button>
                </form>
              </div>
            </div>

            <div className="sis-box">
              <div className="sis-box-header"><span>Application Question Builder</span></div>
              <div className="sis-box-body">
                <select className="form-select mb-2" value={qTypeId} onChange={(e) => setQTypeId(e.target.value)}>
                  <option value="">-- Select Certificate Type --</option>
                  {certTypes.map((ct) => <option key={ct.id} value={ct.id}>{ct.name}</option>)}
                </select>
                <div className="d-flex gap-1 mb-2">
                  <input className="form-control" placeholder="Question text..." value={qText} onChange={(e) => setQText(e.target.value)} />
                  <select className="form-select" style={{ maxWidth: 120 }} value={qAnswerType} onChange={(e) => setQAnswerType(e.target.value)}>
                    <option value="yes_no">Yes/No</option>
                    <option value="text">Text</option>
                    <option value="date">Date</option>
                  </select>
                  <button
                    type="button"
                    className="btn sis-btn btn-outline-primary"
                    onClick={() => {
                      if (!qText.trim()) return;
                      setQDraftList((prev) => [...prev, { order: prev.length + 1, question_text: qText.trim(), answer_type: qAnswerType, is_required: true }]);
                      setQText("");
                    }}
                  >
                    Add
                  </button>
                </div>
                {qDraftList.map((qd, i) => (
                  <div key={i} className="small border-bottom py-1">{qd.order}. {qd.question_text} ({qd.answer_type})</div>
                ))}
                {qTypeId && qDraftList.length > 0 && (
                  <button
                    type="button"
                    className="btn sis-btn sis-btn-success mt-2"
                    onClick={async () => {
                      await apiRequest(`/api/admin/certificate-types/${qTypeId}/questions/`, {
                        method: "POST",
                        body: JSON.stringify({ questions: qDraftList }),
                      });
                      setMsg("Saved new question version.");
                      setQDraftList([]);
                      await loadAll();
                    }}
                  >
                    Save Questions
                  </button>
                )}
              </div>
            </div>
          </div>

          <div className="col-md-7">
            <DataTable
              title="Configured Certificate Types"
              rows={certTypes}
              rowKey={(ct) => ct.id}
              columns={[
                { key: "name", header: "Certificate Type", render: (ct) => ct.name },
                { key: "event_name", header: "Event", render: (ct) => ct.event_name || "-" },
                { key: "template_name", header: "Template", render: (ct) => ct.template_name || "Unassigned" },
                { key: "is_enabled", header: "Status", render: (ct) => (ct.is_enabled ? "Enabled" : "Disabled") },
              ]}
            />
          </div>
        </div>
      )}

      {activeNav === "templates" && (
        <>
          <div className="sis-box">
            <div className="sis-box-header"><span>Upload PDF Certificate Template</span></div>
            <div className="sis-box-body">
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
                <button type="submit" className="btn sis-btn sis-btn-primary">Upload & Detect Placeholders</button>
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
              { key: "warnings", header: "Notes", render: (t) => t.detection_warnings?.join(" ") || "Ready" },
              {
                key: "action",
                header: "Action",
                render: (t) => (
                  <button
                    type="button"
                    className="btn btn-sm sis-btn sis-btn-primary"
                    onClick={() => {
                      setEditingTpl(JSON.parse(JSON.stringify(t)));
                      setPreviewResult(null);
                    }}
                  >
                    Configure & Preview
                  </button>
                ),
              },
            ]}
          />

          {editingTpl && (
            <div className="sis-box">
              <div className="sis-box-header">
                <span>Template Formatting & Live PDF Preview: {editingTpl.name}</span>
                <button type="button" className="btn btn-sm btn-light sis-btn" onClick={() => setEditingTpl(null)}>
                  Close
                </button>
              </div>
              <div className="sis-box-body">
                <div className="mb-2 d-flex gap-2 flex-wrap">
                  <button
                    type="button"
                    className="btn btn-sm sis-btn btn-outline-secondary"
                    onClick={() => setPreviewValues({ ...previewValues, STUDENT_NAME: "Anand K", REGISTER_NUMBER: "9925009002" })}
                  >
                    Short Name
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm sis-btn btn-outline-secondary"
                    onClick={() => setPreviewValues({ ...previewValues, STUDENT_NAME: "Thiruvengadam Balasubramanian Venkataramananathan — José" })}
                  >
                    Long Name
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm sis-btn btn-outline-secondary"
                    onClick={() => setPreviewValues({ ...previewValues, REGISTER_NUMBER: "KARE-2026-MECH-9925009002-HONOURS" })}
                  >
                    Long Reg No
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm sis-btn btn-outline-secondary"
                    onClick={() =>
                      setPreviewValues({
                        ...previewValues,
                        DEPARTMENT: "Department of Mechanical and Automation Engineering",
                        COURSE_NAME: "Industrial Automation, Robotics & Intelligent Control Systems",
                      })
                    }
                  >
                    Long Dept / Course
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm sis-btn sis-btn-primary"
                    onClick={async () => {
                      const res = await apiRequest<any>(`/api/admin/templates/${editingTpl.id}/preview/`, {
                        method: "POST",
                        body: JSON.stringify({
                          placeholders_json: editingTpl.placeholders_json,
                          values: previewValues,
                        }),
                      });
                      setPreviewResult(res);
                    }}
                  >
                    Render Live PDF Preview
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm sis-btn sis-btn-success"
                    onClick={async () => {
                      await apiRequest(`/api/admin/templates/${editingTpl.id}/`, {
                        method: "PATCH",
                        body: JSON.stringify({ placeholders_json: editingTpl.placeholders_json }),
                      });
                      setMsg("Saved template placeholder configuration.");
                      await loadAll();
                    }}
                  >
                    Save Formatting
                  </button>
                </div>

                <div className="row g-3">
                  <div className="col-md-6">
                    <table className="sis-data-table">
                      <thead>
                        <tr>
                          <th>Field</th>
                          <th>Font / Size / Min</th>
                          <th>Width (pt)</th>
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
                              <div className="d-flex gap-1">
                                <input
                                  type="number"
                                  className="form-control form-control-sm"
                                  value={p.font_size || 24}
                                  onChange={(e) => {
                                    const next = [...editingTpl.placeholders_json];
                                    next[idx] = { ...p, font_size: Number(e.target.value) };
                                    setEditingTpl({ ...editingTpl, placeholders_json: next });
                                  }}
                                />
                                <input
                                  type="number"
                                  className="form-control form-control-sm"
                                  value={p.min_font_size || 8}
                                  onChange={(e) => {
                                    const next = [...editingTpl.placeholders_json];
                                    next[idx] = { ...p, min_font_size: Number(e.target.value) };
                                    setEditingTpl({ ...editingTpl, placeholders_json: next });
                                  }}
                                />
                              </div>
                            </td>
                            <td>
                              <input
                                type="number"
                                className="form-control form-control-sm"
                                value={p.available_width || 240}
                                onChange={(e) => {
                                  const next = [...editingTpl.placeholders_json];
                                  next[idx] = { ...p, available_width: Number(e.target.value) };
                                  setEditingTpl({ ...editingTpl, placeholders_json: next });
                                }}
                              />
                            </td>
                            <td>
                              <select
                                className="form-select form-select-sm mb-1"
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
                              <div className="d-flex gap-2 small">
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
                        <div className="small mb-2 text-muted">
                          Fitted Sizes:{" "}
                          {Object.entries(previewResult.chosen_font_sizes || {})
                            .map(([k, v]) => `${k}: ${v}pt`)
                            .join(" | ")}
                        </div>
                        <img
                          src={`data:image/png;base64,${previewResult.preview_png_base64}`}
                          alt="Live Certificate Preview"
                          className="img-fluid border"
                        />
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
          <div className="sis-box">
            <div className="sis-box-header">
              <span>Zero-Trust Security & Backup Controls</span>
            </div>
            <div className="sis-box-body d-flex gap-2 flex-wrap">
              <button
                type="button"
                className="btn sis-btn sis-btn-primary"
                onClick={async () => {
                  const res = await apiRequest<any>("/api/admin/audit-logs/verify/");
                  setMsg(`Audit Chain: ${res.message} (${res.checked_entries} entries verified)`);
                }}
              >
                Verify Audit Hash Chain
              </button>
              <button
                type="button"
                className="btn sis-btn sis-btn-success"
                onClick={async () => {
                  try {
                    const res = await apiRequest<any>("/api/admin/backups/", { method: "POST" });
                    setMsg(`Encrypted backup created & verified: ${res.filename} (${res.file_count} files)`);
                  } catch (e: any) {
                    const pw = window.prompt("Re-authentication required. Enter your Admin password:");
                    if (!pw) return;
                    await apiRequest("/api/auth/reauthenticate/", { method: "POST", body: JSON.stringify({ password: pw }) });
                    const res = await apiRequest<any>("/api/admin/backups/", { method: "POST" });
                    setMsg(`Encrypted backup created & verified: ${res.filename} (${res.file_count} files)`);
                  }
                }}
              >
                Create Encrypted Backup
              </button>
              <button
                type="button"
                className="btn sis-btn sis-btn-warning"
                onClick={async () => {
                  const pw = window.prompt("Re-authentication required to rotate encryption keys. Enter Admin password:");
                  if (!pw) return;
                  await apiRequest("/api/auth/reauthenticate/", { method: "POST", body: JSON.stringify({ password: pw }) });
                  const res = await apiRequest<any>("/api/admin/security/rotate-keys/", { method: "POST" });
                  setMsg(`Keys rotated to v${res.active_key_version} (Workbooks: ${res.rotated_workbooks}, Certs: ${res.rotated_certificates})`);
                }}
              >
                Rotate Encryption Keys
              </button>
            </div>
          </div>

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
    </PortalShell>
  );
};
