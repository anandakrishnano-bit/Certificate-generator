import React from "react";
import { withPortalParam } from "../api/client";

interface InspectionComparisonPanelProps {
  requestData: any;
  masterFields?: Array<{ key: string; label: string; value: string }>;
}

const CATEGORY_STYLE: Record<string, { cls: string; fallbackLabel: string }> = {
  MATCH: { cls: "cms-ver-badge cms-ver-match", fallbackLabel: "Matches Official Data" },
  MISMATCH: { cls: "cms-ver-badge cms-ver-mismatch", fallbackLabel: "Mismatch" },
  MISSING: { cls: "cms-ver-badge cms-ver-missing", fallbackLabel: "Missing Data" },
  MANUAL_REVIEW: { cls: "cms-ver-badge cms-ver-missing", fallbackLabel: "Manual Review Required" },
  ADDITIONAL: { cls: "cms-ver-badge cms-ver-na", fallbackLabel: "Additional Student Info" },
  UNAVAILABLE: { cls: "cms-ver-badge cms-ver-unavailable", fallbackLabel: "Unavailable" },
};

export const InspectionComparisonPanel: React.FC<InspectionComparisonPanelProps> = ({
  requestData,
  masterFields,
}) => {
  const vr = requestData?.verification_report;
  const sec = vr?.sections || {};
  const officialSection = sec.official_database_information || {};
  const studentSection = sec.student_information || {};
  const sbsRows: any[] = sec.side_by_side_verification || [];
  const missingItems: any[] = sec.missing_information || [];
  const addDocs = sec.additional_information_and_documents || {};
  const summary = vr?.summary || {};

  const derivedMasterFields: Array<{ key: string; label: string; value: string }> =
    masterFields && masterFields.length > 0
      ? masterFields
      : Object.entries(officialSection.fields || {}).map(([k, v]) => ({
          key: k,
          label: k.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase()),
          value: String(v ?? ""),
        }));

  return (
    <div className="mb-3">
      {vr && !vr.connector_available && (
        <div className="alert alert-warning rounded-0 py-2 mb-3">
          <strong>Official Verification Source Unavailable:</strong>{" "}
          {vr.connector_error ||
            "Cannot reach the authoritative record source right now. You may mark Under Review, but avoid final approval until comparison succeeds."}
        </div>
      )}

      <div className="d-flex flex-wrap gap-2 align-items-center justify-content-between p-2 mb-3 border bg-light small">
        <div>
          <strong>Read-Only Integrity Rule:</strong> Official Master Database fields remain authoritative and are never
          overwritten by student-submitted answers.
        </div>
        <div className="d-flex flex-wrap gap-2">
          <span className="cms-ver-badge cms-ver-match">{summary.matches ?? 0} Matches</span>
          <span className="cms-ver-badge cms-ver-mismatch">{summary.mismatches ?? 0} Mismatches</span>
          <span className="cms-ver-badge cms-ver-missing">{summary.missing_count ?? 0} Missing</span>
          <span className="cms-ver-badge cms-ver-na">{summary.additional_count ?? 0} Additional</span>
        </div>
      </div>

      {/* Distinct Two-Column Overview */}
      <div className="row g-3 mb-3">
        <div className="col-12 col-lg-6">
          <div className="border h-100 bg-white">
            <div className="px-3 py-2 border-bottom bg-light d-flex justify-content-between align-items-center">
              <strong className="small text-uppercase">Official Master Data (Authoritative)</strong>
              <span className="badge bg-secondary rounded-0">
                {vr?.official_record_status || officialSection.record_status || "N/A"}
              </span>
            </div>
            <div className="p-2">
              <table className="cms-kv-table mb-0">
                <tbody>
                  <tr>
                    <td className="cms-kv-label">Data Source</td>
                    <td>{vr?.official_source === "local_connector" ? "Administrator Local Excel Connector" : "Private Master Database"}</td>
                  </tr>
                  {derivedMasterFields.length === 0 ? (
                    <tr>
                      <td colSpan={2} className="text-muted small py-2">
                        No official master record values retrieved for this request.
                      </td>
                    </tr>
                  ) : (
                    derivedMasterFields.map((mf) => (
                      <tr key={mf.key}>
                        <td className="cms-kv-label">{mf.label}</td>
                        <td>{mf.value ? <strong>{mf.value}</strong> : <span className="text-muted">(Empty in Master DB)</span>}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>

        <div className="col-12 col-lg-6">
          <div className="border h-100 bg-white">
            <div className="px-3 py-2 border-bottom bg-light d-flex justify-content-between align-items-center">
              <strong className="small text-uppercase">Student Submitted Data (Applicant Input)</strong>
              <span className="badge bg-info text-dark rounded-0">
                {requestData?.reference_number}
              </span>
            </div>
            <div className="p-2">
              <table className="cms-kv-table mb-0">
                <tbody>
                  <tr>
                    <td className="cms-kv-label">Submitted Identity</td>
                    <td>
                      {studentSection.full_name || requestData?.student_name} (
                      <code>{studentSection.registration_number || requestData?.registration_number}</code>)
                    </td>
                  </tr>
                  <tr>
                    <td className="cms-kv-label">Certificate Type</td>
                    <td>{studentSection.certificate_type || requestData?.certificate_type_name}</td>
                  </tr>
                  <tr>
                    <td className="cms-kv-label">Current Status</td>
                    <td><strong>{requestData?.status_label}</strong></td>
                  </tr>
                  <tr>
                    <td className="cms-kv-label">Eligibility Rules</td>
                    <td>
                      {requestData?.eligibility_passed
                        ? "Passed"
                        : `Flagged: ${(requestData?.eligibility_flags || []).join("; ")}`}
                    </td>
                  </tr>
                  {(requestData?.answers_json || []).map((ans: any, idx: number) => (
                    <tr key={idx}>
                      <td className="cms-kv-label">{ans.question_text}</td>
                      <td>{ans.answer || <span className="text-muted">(Not answered)</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </div>

      {/* Aligned Field-by-Field Comparison */}
      <div className="border bg-white mb-3">
        <div className="px-3 py-2 border-bottom bg-light">
          <strong className="small text-uppercase">Field-by-Field Alignment: Official Master Data vs. Student Submitted Data</strong>
        </div>
        <div className="table-responsive">
          <table className="table table-bordered table-sm mb-0">
            <thead className="table-light">
              <tr>
                <th>Field / Question</th>
                <th>Official Master Data</th>
                <th>Student Submitted Data</th>
                <th>Comparison Outcome</th>
              </tr>
            </thead>
            <tbody>
              {sbsRows.length === 0 ? (
                <tr>
                  <td colSpan={4} className="text-center text-muted py-2">
                    No comparable fields configured for this request.
                  </td>
                </tr>
              ) : (
                sbsRows.map((row, idx) => {
                  const cat = row.comparison_category || (row.status === "MATCH" ? "MATCH" : row.status === "MISMATCH" ? "MISMATCH" : "ADDITIONAL");
                  const st = CATEGORY_STYLE[cat] || CATEGORY_STYLE.ADDITIONAL;
                  const rowBg = cat === "MISMATCH" ? "table-danger" : cat === "MISSING" ? "table-warning" : "";
                  return (
                    <tr key={idx} className={rowBg}>
                      <td>
                        <div className="fw-semibold">{row.question}</div>
                        {row.mapped_column && (
                          <div className="small text-muted">Master Column: <code>{row.mapped_column}</code></div>
                        )}
                      </td>
                      <td>
                        {row.official_value === null ? (
                          <span className="text-muted small">Not stored in Master DB</span>
                        ) : row.official_value ? (
                          row.official_value
                        ) : (
                          <span className="text-muted small">(Empty cell)</span>
                        )}
                      </td>
                      <td>{row.student_value || <span className="text-muted small">(Not provided)</span>}</td>
                      <td>
                        <span className={st.cls}>{row.status_label || st.fallbackLabel}</span>
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* Missing & Supporting Attachments */}
      <div className="row g-3">
        <div className="col-12 col-md-6">
          <div className="border p-2 h-100 bg-white">
            <div className="small fw-bold border-bottom pb-1 mb-2">Missing / Unmatched Items</div>
            {missingItems.length === 0 ? (
              <div className="small text-muted">No missing or broken fields detected.</div>
            ) : (
              <ul className="small mb-0 ps-3">
                {missingItems.map((m, i) => (
                  <li key={i}>
                    <strong>{m.field}:</strong> {m.issue}
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
        <div className="col-12 col-md-6">
          <div className="border p-2 h-100 bg-white">
            <div className="small fw-bold border-bottom pb-1 mb-2">Supporting Documents & Extra Details</div>
            {(addDocs.additional_responses || []).map((ar: any, i: number) => (
              <div key={i} className="small mb-1">
                <strong>{ar.question}:</strong> {ar.answer || "—"}
              </div>
            ))}
            {(addDocs.attachments || requestData?.attachments || []).length === 0 ? (
              <div className="small text-muted">No supporting documents attached.</div>
            ) : (
              <ul className="small mb-0 ps-3">
                {(addDocs.attachments || requestData?.attachments || []).map((att: any) => (
                  <li key={att.id}>
                    <a href={withPortalParam(`/api/attachments/${att.id}/download/`)} target="_blank" rel="noreferrer">
                      {att.filename || att.original_filename}
                    </a>{" "}
                    ({att.size_bytes} bytes)
                  </li>
                ))}
              </ul>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};
