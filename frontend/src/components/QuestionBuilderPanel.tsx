import React, { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../api/client";
import { CmsInlineSpinner } from "./CmsLoader";

interface QuestionItem {
  id?: string;
  order: number;
  question_text: string;
  help_text: string;
  answer_type: "text" | "yes_no" | "mcq" | "number" | "email" | "date" | "file_upload";
  options_json: string[];
  is_required: boolean;
  validation_rules_json: {
    placeholder?: string;
    min_length?: string;
    max_length?: string;
    min_value?: string;
    max_value?: string;
    pattern?: string;
  };
  verification_mode: "auto_compare" | "manual_review" | "supplementary";
  mapped_workbook_id: string | null;
  mapped_sheet: string;
  mapped_column_name: string;
  mapped_field_key: string;
  template_placeholder_key: string;
}

const RESERVED_TEMPLATE_KEYS = new Set([
  "CERTIFICATE_NUMBER",
  "EVENT_NAME",
  "EVENT_DATE",
  "FACULTY_NAME",
  "STUDENT_NAME",
  "NAME",
  "FULL_NAME",
  "REGISTER_NUMBER",
  "REG_NO",
  "REGISTRATION_NUMBER",
  "DEPARTMENT",
  "DEPT",
  "STUDENT_EMAIL",
  "EMAIL",
  "BATCH",
  "GRADUATION_YEAR",
  "PASSOUT_YEAR",
  "GRAD_YEAR",
]);

function normalizePlaceholderInput(raw: string): string {
  return raw
    .replace(/[{}]/g, "")
    .trim()
    .toUpperCase()
    .replace(/[^A-Z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "");
}

interface QuestionBuilderPanelProps {
  certTypes: any[];
  templates?: any[];
  onSaved?: () => Promise<void> | void;
}

const ANSWER_TYPE_LABELS: Record<QuestionItem["answer_type"], string> = {
  text: "Short Text",
  yes_no: "Yes / No Choice",
  mcq: "Multiple Choice (Dropdown)",
  number: "Numeric Value",
  email: "Email Address",
  date: "Calendar Date",
  file_upload: "Supporting Document Note",
};

const emptyDraft = (order: number): QuestionItem => ({
  order,
  question_text: "",
  help_text: "",
  answer_type: "text",
  options_json: [],
  is_required: true,
  validation_rules_json: {},
  verification_mode: "auto_compare",
  mapped_workbook_id: null,
  mapped_sheet: "",
  mapped_column_name: "",
  mapped_field_key: "",
  template_placeholder_key: "",
});

export const QuestionBuilderPanel: React.FC<QuestionBuilderPanelProps> = ({
  certTypes,
  templates = [],
  onSaved,
}) => {
  const [selectedTypeId, setSelectedTypeId] = useState("");
  const [questions, setQuestions] = useState<QuestionItem[]>([]);
  const [draft, setDraft] = useState<QuestionItem>(emptyDraft(1));
  const [editingIndex, setEditingIndex] = useState<number | null>(null);
  const [optionsText, setOptionsText] = useState("");
  const [showAdvancedOptions, setShowAdvancedOptions] = useState(false);

  // Dynamic schema loaded from uploaded Master Excel datasets
  const [schemaDatasets, setSchemaDatasets] = useState<any[]>([]);
  const [schemaFields, setSchemaFields] = useState<any[]>([]);
  const [previewAnswers, setPreviewAnswers] = useState<Record<number, string>>({});

  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const loadSchema = useCallback(async () => {
    try {
      const res = await apiRequest<{ datasets: any[]; fields: any[] }>("/api/admin/workbooks/schema/");
      setSchemaDatasets(res.datasets || []);
      setSchemaFields(res.fields || []);
    } catch {
      setSchemaDatasets([]);
    }
  }, []);

  useEffect(() => {
    loadSchema();
  }, [loadSchema]);

  const handleSelectType = async (typeId: string) => {
    setSelectedTypeId(typeId);
    setMsg("");
    setErr("");
    setEditingIndex(null);
    setDraft(emptyDraft(1));
    setOptionsText("");
    setShowAdvancedOptions(false);
    setPreviewAnswers({});
    if (!typeId) {
      setQuestions([]);
      return;
    }
    setLoading(true);
    try {
      await loadSchema();
      const res = await apiRequest<{ questions: any[] }>(`/api/student/certificate-types/${typeId}/questions/`);
      const loaded: QuestionItem[] = (res.questions || []).map((q, idx) => ({
        id: q.id,
        order: q.order || idx + 1,
        question_text: q.question_text || "",
        help_text: q.help_text || "",
        answer_type: q.answer_type || "text",
        options_json: q.options_json || [],
        is_required: q.is_required !== false,
        validation_rules_json: q.validation_rules_json || {},
        verification_mode:
          q.verification_mode ||
          (q.requires_human_judgment ? "manual_review" : q.is_additional_info ? "supplementary" : "auto_compare"),
        mapped_workbook_id: q.mapped_workbook_id || null,
        mapped_sheet: q.mapped_sheet || "",
        mapped_column_name: q.mapped_column_name || "",
        mapped_field_key: q.mapped_field_key || "",
        template_placeholder_key: q.template_placeholder_key || "",
      }));
      setQuestions(loaded);
      setDraft(emptyDraft(loaded.length + 1));
    } catch (e: any) {
      setErr(e?.message || "Failed to load certificate type questions.");
    } finally {
      setLoading(false);
    }
  };

  const selectedCertType = certTypes.find((c) => c.id === selectedTypeId);
  const linkedTemplate = templates.find((t) => t.id === selectedCertType?.template_id);
  const customTemplatePlaceholders: string[] = Array.from(
    new Set(
      (linkedTemplate?.placeholders_json || [])
        .map((p: any) => String(p?.key || "").trim().toUpperCase())
        .filter((k: string) => Boolean(k) && !RESERVED_TEMPLATE_KEYS.has(k))
    )
  );

  const selectedDataset = schemaDatasets.find((d) => d.id === draft.mapped_workbook_id);
  const availableColumns: any[] = selectedDataset
    ? selectedDataset.columns || []
    : schemaFields.map((f) => ({
        column_name: f.source_column || f.label,
        field_key: f.key,
        field_label: f.label,
        data_type: f.data_type,
        is_duplicate_header: false,
      }));

  const handleDatasetChange = (wbId: string) => {
    if (!wbId) {
      setDraft((prev) => ({
        ...prev,
        mapped_workbook_id: null,
        mapped_sheet: "",
        mapped_column_name: "",
        mapped_field_key: "",
      }));
      return;
    }
    const ds = schemaDatasets.find((d) => d.id === wbId);
    setDraft((prev) => ({
      ...prev,
      mapped_workbook_id: wbId,
      mapped_sheet: ds?.selected_sheet || "",
      mapped_column_name: "",
      mapped_field_key: "",
    }));
  };

  const handleColumnChange = (colName: string) => {
    const match = availableColumns.find((c) => c.column_name === colName);
    setDraft((prev) => ({
      ...prev,
      mapped_column_name: colName,
      mapped_field_key: match?.field_key || prev.mapped_field_key || "",
    }));
  };

  const handleAddOrUpdateQuestion = (e: React.FormEvent) => {
    e.preventDefault();
    setErr("");
    if (!draft.question_text.trim()) {
      setErr("Enter the question label students will see.");
      return;
    }
    const parsedOptions =
      draft.answer_type === "mcq"
        ? optionsText
            .split(",")
            .map((s) => s.trim())
            .filter(Boolean)
        : [];
    if (draft.answer_type === "mcq" && parsedOptions.length === 0) {
      setErr("Add at least one choice (comma-separated) for Multiple Choice questions.");
      return;
    }

    const normalizedTplKey = draft.template_placeholder_key
      ? normalizePlaceholderInput(draft.template_placeholder_key)
      : "";
    if (normalizedTplKey && RESERVED_TEMPLATE_KEYS.has(normalizedTplKey)) {
      setErr(
        `Placeholder "${normalizedTplKey}" is reserved for official institutional records and cannot be linked directly to a student answer.`
      );
      return;
    }

    const item: QuestionItem = {
      ...draft,
      question_text: draft.question_text.trim(),
      options_json: parsedOptions,
      template_placeholder_key: normalizedTplKey,
      ...(draft.verification_mode !== "auto_compare"
        ? {
            mapped_workbook_id: null,
            mapped_sheet: "",
            mapped_column_name: "",
            mapped_field_key: "",
          }
        : {}),
    };

    if (editingIndex !== null) {
      const next = [...questions];
      next[editingIndex] = { ...item, order: editingIndex + 1 };
      setQuestions(next);
      setEditingIndex(null);
      setDraft(emptyDraft(next.length + 1));
    } else {
      const next = [...questions, { ...item, order: questions.length + 1 }];
      setQuestions(next);
      setDraft(emptyDraft(next.length + 1));
    }
    setOptionsText("");
    setShowAdvancedOptions(false);
  };

  const startEditQuestion = (idx: number) => {
    const q = questions[idx];
    const vr = q.validation_rules_json || {};
    setEditingIndex(idx);
    setDraft(JSON.parse(JSON.stringify(q)));
    setOptionsText((q.options_json || []).join(", "));
    setShowAdvancedOptions(
      Boolean(vr.min_length || vr.max_length || vr.min_value || vr.max_value || vr.pattern)
    );
    setErr("");
  };

  const moveQuestion = (idx: number, dir: -1 | 1) => {
    const target = idx + dir;
    if (target < 0 || target >= questions.length) return;
    const copy = [...questions];
    const [moved] = copy.splice(idx, 1);
    copy.splice(target, 0, moved);
    setQuestions(copy.map((item, i) => ({ ...item, order: i + 1 })));
    if (editingIndex === idx) {
      setEditingIndex(target);
    } else if (editingIndex === target) {
      setEditingIndex(idx);
    }
  };

  const removeQuestion = (idx: number) => {
    const next = questions.filter((_, i) => i !== idx).map((item, i) => ({ ...item, order: i + 1 }));
    setQuestions(next);
    if (editingIndex === idx) {
      setEditingIndex(null);
      setDraft(emptyDraft(next.length + 1));
      setOptionsText("");
      setShowAdvancedOptions(false);
    } else if (editingIndex !== null && editingIndex > idx) {
      setEditingIndex(editingIndex - 1);
    }
  };

  const handleSaveVersion = async () => {
    if (!selectedTypeId) return;
    setSaving(true);
    setErr("");
    setMsg("");
    try {
      const res = await apiRequest<{ question_version: number; questions: any[] }>(
        `/api/admin/certificate-types/${selectedTypeId}/questions/`,
        {
          method: "POST",
          body: JSON.stringify({ questions }),
        }
      );
      setMsg(`Saved question configuration (v${res.question_version}) with ${res.questions.length} question(s).`);
      await handleSelectType(selectedTypeId);
      await onSaved?.();
    } catch (e: any) {
      setErr(e?.message || "Failed to save question configuration.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="cms-box">
      <div className="cms-box-header">
        <span>Application Question Builder & Master Column Mapping</span>
      </div>
      <div className="cms-box-body">
        {err && <div className="alert alert-danger rounded-0 py-2 small">{err}</div>}
        {msg && <div className="alert alert-success rounded-0 py-2 small">{msg}</div>}

        <div className="mb-3">
          <label className="form-label fw-semibold small mb-1">1. Choose Certificate Type to Configure</label>
          <select
            className="form-select form-select-sm"
            value={selectedTypeId}
            onChange={(e) => handleSelectType(e.target.value)}
          >
            <option value="">-- Select Certificate Type --</option>
            {certTypes.map((ct) => (
              <option key={ct.id} value={ct.id}>
                {ct.name} {ct.event_name ? `(${ct.event_name})` : ""} — v{ct.question_version}
              </option>
            ))}
          </select>
        </div>

        {loading && <div className="small text-muted mb-2"><CmsInlineSpinner label="Loading configured questions..." /></div>}

        {selectedTypeId && !loading && (
          <>
            <form onSubmit={handleAddOrUpdateQuestion} className="border p-3 bg-light mb-3">
              <div className="fw-semibold small mb-2">
                {editingIndex !== null ? `Editing Question #${editingIndex + 1}` : "2. Add / Configure Question"}
              </div>

              <div className="row g-2 mb-2">
                <div className="col-12 col-md-7">
                  <label className="form-label small mb-1">Question Prompt Shown to Students</label>
                  <input
                    className="form-control form-control-sm"
                    placeholder="e.g. What is your register number?"
                    value={draft.question_text}
                    onChange={(e) => setDraft({ ...draft, question_text: e.target.value })}
                    required
                  />
                </div>
                <div className="col-6 col-md-3">
                  <label className="form-label small mb-1">Answer Format</label>
                  <select
                    className="form-select form-select-sm"
                    value={draft.answer_type}
                    onChange={(e) => setDraft({ ...draft, answer_type: e.target.value as QuestionItem["answer_type"] })}
                  >
                    {Object.entries(ANSWER_TYPE_LABELS).map(([k, lbl]) => (
                      <option key={k} value={k}>{lbl}</option>
                    ))}
                  </select>
                </div>
                <div className="col-6 col-md-2 d-flex align-items-end">
                  <label className="form-check-label small d-flex align-items-center gap-1 pb-1">
                    <input
                      type="checkbox"
                      className="form-check-input"
                      checked={draft.is_required}
                      onChange={(e) => setDraft({ ...draft, is_required: e.target.checked })}
                    />
                    Required Answer
                  </label>
                </div>
              </div>

              {draft.answer_type === "mcq" && (
                <div className="mb-2">
                  <label className="form-label small mb-1">Dropdown Choices (comma-separated)</label>
                  <input
                    className="form-control form-control-sm"
                    placeholder="e.g. Participant, Winner, Runner-Up"
                    value={optionsText}
                    onChange={(e) => setOptionsText(e.target.value)}
                  />
                </div>
              )}

              <div className="row g-2 mb-2">
                <div className="col-12 col-md-6">
                  <label className="form-label small mb-1">Student Help Hint (optional)</label>
                  <input
                    className="form-control form-control-sm"
                    placeholder="Plain guidance shown under the input box"
                    value={draft.help_text}
                    onChange={(e) => setDraft({ ...draft, help_text: e.target.value })}
                  />
                </div>
                <div className="col-12 col-md-6">
                  <label className="form-label small mb-1">How Reviewers Check This Answer</label>
                  <select
                    className="form-select form-select-sm"
                    value={draft.verification_mode}
                    onChange={(e) => {
                      const nextMode = e.target.value as QuestionItem["verification_mode"];
                      setDraft((prev) => ({
                        ...prev,
                        verification_mode: nextMode,
                        ...(nextMode !== "auto_compare"
                          ? {
                              mapped_workbook_id: null,
                              mapped_sheet: "",
                              mapped_column_name: "",
                              mapped_field_key: "",
                            }
                          : {}),
                      }));
                    }}
                  >
                    <option value="auto_compare">Compare Against Official Master Column</option>
                    <option value="manual_review">Requires Manual Faculty / Admin Inspection</option>
                    <option value="supplementary">Supporting Extra Detail Only (No DB Match Check)</option>
                  </select>
                </div>
              </div>

              <div className="small text-muted mb-2">
                {draft.verification_mode === "auto_compare" &&
                  "Compares what the student submits with the linked Master Excel cell during review without ever auto-verifying unverified values."}
                {draft.verification_mode === "manual_review" &&
                  "Flags the response so a faculty reviewer must inspect supporting proof before approving."}
                {draft.verification_mode === "supplementary" &&
                  "Collects helpful application context without blocking or flagging Master Database comparison."}
              </div>

              <div className="border p-2 bg-white mb-2">
                <label className="form-label small fw-semibold mb-1">
                  Fill Custom Certificate Template Placeholder (Optional)
                </label>
                <input
                  list="cms-custom-template-placeholders"
                  className="form-control form-control-sm"
                  placeholder="e.g. INTERNSHIP_DAYS (fills {{INTERNSHIP_DAYS}} on the issued PDF)"
                  value={draft.template_placeholder_key}
                  onChange={(e) => setDraft({ ...draft, template_placeholder_key: e.target.value })}
                  onBlur={(e) => {
                    const norm = normalizePlaceholderInput(e.target.value);
                    if (norm !== e.target.value) {
                      setDraft((prev) => ({ ...prev, template_placeholder_key: norm }));
                    }
                  }}
                />
                <datalist id="cms-custom-template-placeholders">
                  {customTemplatePlaceholders.map((k) => (
                    <option key={k} value={k} />
                  ))}
                </datalist>
                <div className="small text-muted mt-1">
                  {draft.template_placeholder_key ? (
                    <>
                      Approved student answer will populate{" "}
                      <code>{`{{${normalizePlaceholderInput(draft.template_placeholder_key)}}}`}</code> in the
                      generated certificate PDF.
                    </>
                  ) : (
                    "Leave blank unless this student answer should directly fill a custom {{PLACEHOLDER}} in the certificate PDF template."
                  )}
                </div>
                {customTemplatePlaceholders.length > 0 && (
                  <div className="d-flex flex-wrap align-items-center gap-1 mt-1 small">
                    <span className="text-muted">Template placeholders:</span>
                    {customTemplatePlaceholders.map((k) => (
                      <button
                        key={k}
                        type="button"
                        className="btn btn-sm btn-outline-secondary py-0 px-1"
                        onClick={() => setDraft({ ...draft, template_placeholder_key: k })}
                      >
                        {`{{${k}}}`}
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* Dynamic Master Dataset & Column Mapping (only when Compare Against Official Master Column is active) */}
              {draft.verification_mode === "auto_compare" && (
                <div className="border p-2 bg-white mb-2">
                  <div className="small fw-semibold mb-1">
                    Link Question to Master Database Column (Optional)
                  </div>
                  <div className="row g-2">
                    <div className="col-12 col-md-6">
                      <label className="form-label small mb-1">Master Excel Dataset</label>
                      <select
                        className="form-select form-select-sm"
                        value={draft.mapped_workbook_id || ""}
                        onChange={(e) => handleDatasetChange(e.target.value)}
                      >
                        <option value="">-- Leave Unmapped / Use Configured Fields --</option>
                        {schemaDatasets.map((ds) => (
                          <option key={ds.id} value={ds.id}>
                            {ds.original_filename} ({ds.selected_sheet || "Sheet 1"} · {(ds.columns || []).length} cols)
                          </option>
                        ))}
                      </select>
                    </div>
                    <div className="col-12 col-md-6">
                      <label className="form-label small mb-1">Master Database Column</label>
                      <select
                        className="form-select form-select-sm"
                        value={draft.mapped_column_name || ""}
                        onChange={(e) => handleColumnChange(e.target.value)}
                      >
                        <option value="">-- Do Not Map to a Column (Unmapped) --</option>
                        {availableColumns.map((col, i) => (
                          <option key={`${col.column_name}_${i}`} value={col.column_name}>
                            {col.column_name} ({col.data_type || "text"})
                            {col.is_duplicate_header ? " [Duplicate Header]" : ""}
                          </option>
                        ))}
                      </select>
                    </div>
                  </div>
                  <div className="small text-muted mt-1">
                    {draft.mapped_column_name ? (
                      <>
                        Mapped to official column <code>{draft.mapped_column_name}</code>
                        {selectedDataset ? ` in ${selectedDataset.original_filename}` : ""}. Reviewer comparison will show both values side by side without auto-verifying student input.
                      </>
                    ) : (
                      "Left unmapped: student response will be collected without looking up a Master Database column."
                    )}
                  </div>
                </div>
              )}

              {/* Validation rules grouped under collapsible Advanced Options */}
              {(draft.answer_type === "text" || draft.answer_type === "number" || draft.answer_type === "email") && (
                <div className="mb-2">
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-secondary cms-btn"
                    aria-expanded={showAdvancedOptions}
                    onClick={() => setShowAdvancedOptions((v) => !v)}
                  >
                    {showAdvancedOptions ? "▾ Hide Advanced Options" : "▸ Advanced Options"}
                    {(draft.validation_rules_json.min_length ||
                      draft.validation_rules_json.max_length ||
                      draft.validation_rules_json.min_value ||
                      draft.validation_rules_json.max_value ||
                      draft.validation_rules_json.pattern)
                      ? " (Configured)"
                      : ""}
                  </button>
                  {showAdvancedOptions && (
                    <div className="border p-2 bg-white mt-2">
                      <div className="row g-2">
                        {draft.answer_type === "number" ? (
                          <>
                            <div className="col-6 col-md-3">
                              <label className="form-label small mb-1">Minimum Value</label>
                              <input
                                type="number"
                                className="form-control form-control-sm"
                                value={draft.validation_rules_json.min_value || ""}
                                onChange={(e) =>
                                  setDraft({
                                    ...draft,
                                    validation_rules_json: { ...draft.validation_rules_json, min_value: e.target.value },
                                  })
                                }
                              />
                            </div>
                            <div className="col-6 col-md-3">
                              <label className="form-label small mb-1">Maximum Value</label>
                              <input
                                type="number"
                                className="form-control form-control-sm"
                                value={draft.validation_rules_json.max_value || ""}
                                onChange={(e) =>
                                  setDraft({
                                    ...draft,
                                    validation_rules_json: { ...draft.validation_rules_json, max_value: e.target.value },
                                  })
                                }
                              />
                            </div>
                          </>
                        ) : (
                          <>
                            <div className="col-6 col-md-3">
                              <label className="form-label small mb-1">Min Characters</label>
                              <input
                                type="number"
                                min={0}
                                className="form-control form-control-sm"
                                value={draft.validation_rules_json.min_length || ""}
                                onChange={(e) =>
                                  setDraft({
                                    ...draft,
                                    validation_rules_json: { ...draft.validation_rules_json, min_length: e.target.value },
                                  })
                                }
                              />
                            </div>
                            <div className="col-6 col-md-3">
                              <label className="form-label small mb-1">Max Characters</label>
                              <input
                                type="number"
                                min={1}
                                className="form-control form-control-sm"
                                value={draft.validation_rules_json.max_length || ""}
                                onChange={(e) =>
                                  setDraft({
                                    ...draft,
                                    validation_rules_json: { ...draft.validation_rules_json, max_length: e.target.value },
                                  })
                                }
                              />
                            </div>
                          </>
                        )}
                        <div className="col-12 col-md-6">
                          <label className="form-label small mb-1">Format Pattern (optional regex)</label>
                          <input
                            className="form-control form-control-sm"
                            placeholder="e.g. ^[0-9A-Z-]+$"
                            value={draft.validation_rules_json.pattern || ""}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                validation_rules_json: { ...draft.validation_rules_json, pattern: e.target.value },
                              })
                            }
                          />
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )}

              <div className="d-flex gap-2">
                <button type="submit" className="btn btn-sm cms-btn cms-btn-primary">
                  {editingIndex !== null ? "Update Question" : "+ Add Question to List"}
                </button>
                {editingIndex !== null && (
                  <button
                    type="button"
                    className="btn btn-sm btn-outline-secondary cms-btn"
                    onClick={() => {
                      setEditingIndex(null);
                      setDraft(emptyDraft(questions.length + 1));
                      setOptionsText("");
                      setShowAdvancedOptions(false);
                    }}
                  >
                    Cancel Edit
                  </button>
                )}
              </div>
            </form>

            {/* Configured questions list */}
            <div className="mb-3">
              <div className="d-flex justify-content-between align-items-center mb-1">
                <strong className="small">3. Configured Questions ({questions.length})</strong>
                <button
                  type="button"
                  className="btn btn-sm cms-btn cms-btn-success"
                  disabled={saving}
                  onClick={handleSaveVersion}
                >
                  {saving ? <CmsInlineSpinner label="Saving..." /> : "Save Question Form Configuration"}
                </button>
              </div>
              {questions.length === 0 ? (
                <div className="p-2 border small text-muted bg-light">
                  No questions configured yet. Add questions above and save to update the student application form.
                </div>
              ) : (
                <div className="border bg-white">
                  {questions.map((q, idx) => (
                    <div key={idx} className="p-2 border-bottom d-flex flex-wrap justify-content-between align-items-center gap-2 small">
                      <div>
                        <strong>{idx + 1}. {q.question_text}</strong>{" "}
                        <span className="badge bg-secondary rounded-0">{ANSWER_TYPE_LABELS[q.answer_type]}</span>{" "}
                        <span className="badge bg-light text-dark border rounded-0">{q.is_required ? "Required" : "Optional"}</span>{" "}
                        {q.mapped_column_name && (
                          <span className="badge bg-info text-dark rounded-0">
                            Mapped: {q.mapped_column_name}
                          </span>
                        )}
                        {q.template_placeholder_key && (
                          <span className="badge bg-primary rounded-0 ms-1">
                            {`PDF: {{${q.template_placeholder_key}}}`}
                          </span>
                        )}
                      </div>
                      <div className="d-flex gap-1">
                        <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => moveQuestion(idx, -1)} disabled={idx === 0}>↑</button>
                        <button type="button" className="btn btn-sm btn-outline-secondary" onClick={() => moveQuestion(idx, 1)} disabled={idx === questions.length - 1}>↓</button>
                        <button type="button" className="btn btn-sm btn-outline-primary" onClick={() => startEditQuestion(idx)}>Edit</button>
                        <button type="button" className="btn btn-sm btn-outline-danger" onClick={() => removeQuestion(idx)}>Remove</button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Live Student Application Form Preview */}
            <div className="border p-3 bg-light">
              <div className="small fw-bold text-uppercase mb-2">
                4. Live Student Application Form Preview ({questions.length} Question{questions.length === 1 ? "" : "s"})
              </div>
              {questions.length === 0 ? (
                <div className="small text-muted">Add questions above to preview how students will see this form.</div>
              ) : (
                questions.map((q, idx) => (
                  <div key={idx} className="mb-2 p-2 border bg-white">
                    <label className="form-label fw-semibold small mb-1">
                      {idx + 1}. {q.question_text} {q.is_required && <span className="text-danger">*</span>}
                    </label>
                    {q.help_text && <div className="small text-muted mb-1">{q.help_text}</div>}
                    {q.answer_type === "yes_no" && (
                      <div className="d-flex gap-3 small">
                        {["Yes", "No"].map((opt) => (
                          <label key={opt} className="form-check-label">
                            <input
                              type="radio"
                              className="form-check-input me-1"
                              name={`preview_q_${idx}`}
                              value={opt}
                              checked={previewAnswers[idx] === opt}
                              onChange={(e) => setPreviewAnswers({ ...previewAnswers, [idx]: e.target.value })}
                            />
                            {opt}
                          </label>
                        ))}
                      </div>
                    )}
                    {q.answer_type === "mcq" && (
                      <select
                        className="form-select form-select-sm"
                        value={previewAnswers[idx] || ""}
                        onChange={(e) => setPreviewAnswers({ ...previewAnswers, [idx]: e.target.value })}
                      >
                        <option value="">-- Select --</option>
                        {(q.options_json || []).map((opt) => (
                          <option key={opt} value={opt}>{opt}</option>
                        ))}
                      </select>
                    )}
                    {(q.answer_type === "text" ||
                      q.answer_type === "number" ||
                      q.answer_type === "email" ||
                      q.answer_type === "date") && (
                      <input
                        type={q.answer_type}
                        className="form-control form-control-sm"
                        placeholder={q.validation_rules_json?.placeholder || `Student enters ${ANSWER_TYPE_LABELS[q.answer_type].toLowerCase()}`}
                        minLength={q.validation_rules_json?.min_length ? Number(q.validation_rules_json.min_length) : undefined}
                        maxLength={q.validation_rules_json?.max_length ? Number(q.validation_rules_json.max_length) : undefined}
                        min={q.validation_rules_json?.min_value || undefined}
                        max={q.validation_rules_json?.max_value || undefined}
                        value={previewAnswers[idx] || ""}
                        onChange={(e) => setPreviewAnswers({ ...previewAnswers, [idx]: e.target.value })}
                      />
                    )}
                    {q.answer_type === "file_upload" && (
                      <div className="small text-muted fst-italic">Student attaches a supporting PDF/PNG/JPG file before submitting.</div>
                    )}
                  </div>
                ))
              )}
            </div>
          </>
        )}
      </div>
    </div>
  );
};
