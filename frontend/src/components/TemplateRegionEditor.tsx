import React, { useCallback, useEffect, useRef, useState } from "react";
import { apiRequest } from "../api/client";
import { CmsInlineSpinner } from "./CmsLoader";

export interface TemplatePlaceholderRule {
  rule_id?: string;
  key: string;
  page_number?: number;
  x0: number;
  y0?: number;
  x1: number;
  y1?: number;
  baseline_y: number;
  available_width?: number;
  available_height?: number;
  font_family?: string;
  font_size?: number;
  min_font_size?: number;
  max_font_size?: number;
  bold?: boolean;
  italic?: boolean;
  underline?: boolean;
  multiline?: boolean;
  apply_style_to_line?: boolean;
  color_hex?: string;
  align?: string;
  vertical_align?: string;
  orig_x0?: number;
  orig_x1?: number;
  orig_baseline_y?: number;
  orig_align?: string;
  orig_font_family?: string;
}

interface TemplateRegionEditorProps {
  template: any;
  availableFonts: string[];
  sampleValues: Record<string, string>;
  portalConfig: any;
  onChangeTemplate: (nextTpl: any) => void;
  onChangeSampleValues: (nextVals: Record<string, string>) => void;
  onSaved: () => Promise<void> | void;
  onClose: () => void;
  onError: (msg: string) => void;
  onSuccess: (msg: string) => void;
}

function defaultSampleForKey(key: string): string {
  const k = key.toUpperCase();
  if (k === "STUDENT_NAME") return "Aarav Nair";
  if (k === "REGISTER_NUMBER") return "9925009001";
  if (k === "DEPARTMENT") return "Computer Science & Engineering";
  if (k === "SECTION") return "A";
  if (k === "BATCH") return "2023-2027";
  if (k === "GRADUATION_YEAR") return String(new Date().getFullYear());
  if (k === "HACKATHON_ROLE") return "Winner";
  if (k === "INTERNSHIP_DAYS") return "24";
  if (k === "PROJECT_TITLE") return "Smart Campus Energy Monitor";
  if (k === "MENTOR_NAME") return "Dr. T. Ganesh";
  if (k === "ISSUE_DATE" || k === "EVENT_DATE") return new Date().toISOString().slice(0, 10);
  if (k === "COURSE_NAME") return "Full Stack Web Systems";
  return key.replace(/_/g, " ").toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Mirror render_template_pdf_bytes() geometry exactly so overlays match 1:1. */
function computeEffectiveBox(rule: TemplatePlaceholderRule, pageW: number, pageH: number) {
  const rawX0 = Number(rule.x0 ?? 100);
  const rawX1 = Number(rule.x1 ?? rawX0 + 240);
  const boxW = Math.max(20, rawX1 - rawX0);
  const availW = Math.max(20, Number(rule.available_width ?? boxW));
  const align = String(rule.align || "center").toLowerCase();

  let effX0 = rawX0;
  let effX1 = rawX1;
  if (Math.abs(availW - boxW) > 0.5) {
    if (align === "center") {
      const mid = (rawX0 + rawX1) / 2;
      effX0 = mid - availW / 2;
      effX1 = mid + availW / 2;
    } else if (align === "right") {
      effX0 = rawX1 - availW;
      effX1 = rawX1;
    } else {
      effX0 = rawX0;
      effX1 = rawX0 + availW;
    }
  }

  const fsize = Math.max(6, Number(rule.font_size ?? 18));
  const baseY = Number(rule.baseline_y ?? (Number(rule.y1 ?? 200) - 4));
  const boxY0 = Number(rule.y0 ?? (baseY - fsize * 0.9));
  const boxY1 = Math.max(Number(rule.y1 ?? (baseY + fsize * 0.3)), boxY0 + fsize * 1.1);

  return {
    effX0: Math.max(0, effX0),
    effX1: Math.min(pageW, effX1),
    boxY0: Math.max(0, boxY0),
    boxY1: Math.min(pageH, boxY1),
    baseY,
    fsize,
  };
}

export const TemplateRegionEditor: React.FC<TemplateRegionEditorProps> = ({
  template,
  availableFonts,
  sampleValues,
  portalConfig,
  onChangeTemplate,
  onChangeSampleValues,
  onSaved,
  onClose,
  onError,
  onSuccess,
}) => {
  const rules: TemplatePlaceholderRule[] = template.placeholders_json || [];
  const pageW = Number(template.page_width_pt || 841.89);
  const pageH = Number(template.page_height_pt || 595.28);

  const [selectedIdx, setSelectedIdx] = useState<number>(0);
  const [canvasBg, setCanvasBg] = useState<"original" | "generated" | "side_by_side">("side_by_side");
  const [showRegionBoxes, setShowRegionBoxes] = useState<boolean>(true);
  const [autoPreview, setAutoPreview] = useState<boolean>(true);
  const [previewLoading, setPreviewLoading] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [previewResult, setPreviewResult] = useState<any>(null);
  const [newKeyInput, setNewKeyInput] = useState<string>("");
  const [customFontMode, setCustomFontMode] = useState<Record<number, boolean>>({});

  const canvasRef = useRef<HTMLDivElement | null>(null);
  const previewSeqRef = useRef<number>(0);
  const dragRef = useRef<{
    idx: number;
    mode: "move" | "resize-right";
    startClientX: number;
    startClientY: number;
    origRule: TemplatePlaceholderRule;
  } | null>(null);

  const safeSelectedIdx = rules.length > 0 ? Math.min(selectedIdx, rules.length - 1) : -1;
  const selectedRule = safeSelectedIdx >= 0 ? rules[safeSelectedIdx] : null;

  // Populate default synthetic sample values for detected placeholders on open
  useEffect(() => {
    const missing: Record<string, string> = {};
    let hasMissing = false;
    for (const r of rules) {
      if (!sampleValues[r.key]) {
        missing[r.key] = defaultSampleForKey(r.key);
        hasMissing = true;
      }
    }
    if (hasMissing) {
      onChangeSampleValues({ ...missing, ...sampleValues });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [template.id]);

  const runPreview = useCallback(
    async (rulesOverride?: TemplatePlaceholderRule[], valsOverride?: Record<string, string>) => {
      const seq = ++previewSeqRef.current;
      setPreviewLoading(true);
      try {
        const res = await apiRequest<any>(`/api/admin/templates/${template.id}/preview/`, {
          method: "POST",
          body: JSON.stringify({
            placeholders_json: rulesOverride ?? rules,
            values: valsOverride ?? sampleValues,
          }),
        });
        if (seq === previewSeqRef.current) {
          setPreviewResult(res);
        }
      } catch (e: any) {
        if (seq === previewSeqRef.current) {
          onError(e?.message || "Preview rendering failed.");
        }
      } finally {
        if (seq === previewSeqRef.current) {
          setPreviewLoading(false);
        }
      }
    },
    [template.id, rules, sampleValues, onError]
  );

  // Render initial live preview automatically when opening a template
  useEffect(() => {
    runPreview();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [template.id]);

  // Debounced 1:1 auto-preview whenever fonts, alignment, or coordinates change
  useEffect(() => {
    if (!autoPreview) return;
    const timer = window.setTimeout(() => {
      runPreview();
    }, 350);
    return () => window.clearTimeout(timer);
  }, [autoPreview, rules, sampleValues, runPreview]);

  const updateRule = useCallback(
    (idx: number, patch: Partial<TemplatePlaceholderRule>) => {
      const next = [...rules];
      const cur = next[idx];
      if (!cur) return;
      next[idx] = { ...cur, ...patch };
      onChangeTemplate({ ...template, placeholders_json: next });
    },
    [rules, template, onChangeTemplate]
  );

  const updateWidthAligned = useCallback(
    (idx: number, nextAvailW: number) => {
      const cur = rules[idx];
      if (!cur) return;
      const w = Math.max(20, Math.round(nextAvailW * 10) / 10);
      const align = String(cur.align || "center").toLowerCase();
      let nx0 = Number(cur.x0 ?? 100);
      let nx1 = Number(cur.x1 ?? nx0 + w);
      if (align === "center") {
        const mid = (nx0 + nx1) / 2;
        nx0 = Math.max(0, Math.round((mid - w / 2) * 10) / 10);
        nx1 = Math.min(pageW, Math.round((mid + w / 2) * 10) / 10);
      } else if (align === "right") {
        nx0 = Math.max(0, Math.round((nx1 - w) * 10) / 10);
      } else {
        nx1 = Math.min(pageW, Math.round((nx0 + w) * 10) / 10);
      }
      updateRule(idx, { available_width: w, x0: nx0, x1: nx1 });
    },
    [rules, pageW, updateRule]
  );

  const moveRuleVerticallyToBaseline = useCallback(
    (idx: number, nextBaseY: number) => {
      const cur = rules[idx];
      if (!cur) return;
      const clampedBase = Math.max(8, Math.min(pageH, Math.round(nextBaseY * 10) / 10));
      const oldBase = Number(cur.baseline_y ?? clampedBase);
      const dy = clampedBase - oldBase;
      const fsize = Number(cur.font_size ?? 18);
      const oldY0 = Number(cur.y0 ?? (oldBase - fsize * 0.9));
      const oldY1 = Number(cur.y1 ?? (oldBase + fsize * 0.25));
      updateRule(idx, {
        baseline_y: clampedBase,
        y0: Math.round((oldY0 + dy) * 10) / 10,
        y1: Math.round((oldY1 + dy) * 10) / 10,
      });
    },
    [rules, pageH, updateRule]
  );

  // Pointer drag / resize directly over the 1:1 template canvas
  useEffect(() => {
    const onMove = (ev: PointerEvent) => {
      const st = dragRef.current;
      const el = canvasRef.current;
      if (!st || !el) return;
      const rect = el.getBoundingClientRect();
      if (!rect.width || !rect.height) return;

      const dxPt = ((ev.clientX - st.startClientX) / rect.width) * pageW;
      const dyPt = ((ev.clientY - st.startClientY) / rect.height) * pageH;
      const o = st.origRule;
      const fsize = Number(o.font_size ?? 18);
      const oY0 = Number(o.y0 ?? (Number(o.baseline_y) - fsize * 0.9));
      const oY1 = Number(o.y1 ?? (Number(o.baseline_y) + fsize * 0.25));
      const spanW = Math.max(20, Number(o.x1) - Number(o.x0));

      if (st.mode === "move") {
        const nx0 = Math.max(0, Math.min(pageW - spanW, Number(o.x0) + dxPt));
        const nyBase = Math.max(8, Math.min(pageH - 4, Number(o.baseline_y) + dyPt));
        const actualDy = nyBase - Number(o.baseline_y);
        updateRule(st.idx, {
          x0: Math.round(nx0 * 10) / 10,
          x1: Math.round((nx0 + spanW) * 10) / 10,
          baseline_y: Math.round(nyBase * 10) / 10,
          y0: Math.round((oY0 + actualDy) * 10) / 10,
          y1: Math.round((oY1 + actualDy) * 10) / 10,
          ...(o.available_width ? { available_width: Math.round(Number(o.available_width) * 10) / 10 } : {}),
        });
      } else {
        const curAvail = Number(o.available_width ?? spanW);
        const nextW = Math.max(24, Math.min(pageW, curAvail + dxPt));
        updateWidthAligned(st.idx, nextW);
      }
    };

    const onUp = () => {
      dragRef.current = null;
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, [pageW, pageH, updateRule, updateWidthAligned]);

  const addRegion = () => {
    const nextKey = newKeyInput
      .replace(/[{}]/g, "")
      .trim()
      .toUpperCase()
      .replace(/[^A-Z0-9_]+/g, "_")
      .replace(/^_+|_+$/g, "");
    if (!nextKey) return;
    const midX = pageW / 2;
    const nextRule: TemplatePlaceholderRule = {
      rule_id: `custom-${Date.now()}`,
      key: nextKey,
      page_number: 0,
      x0: Math.round(midX - 150),
      y0: Math.round(pageH * 0.42),
      x1: Math.round(midX + 150),
      y1: Math.round(pageH * 0.42 + 30),
      baseline_y: Math.round(pageH * 0.42 + 24),
      available_width: 300,
      available_height: 30,
      font_family: availableFonts[0] || "Times New Roman",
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
    };
    const nextRules = [...rules, nextRule];
    onChangeTemplate({ ...template, placeholders_json: nextRules });
    if (!sampleValues[nextKey]) {
      onChangeSampleValues({ ...sampleValues, [nextKey]: defaultSampleForKey(nextKey) });
    }
    setSelectedIdx(nextRules.length - 1);
    setNewKeyInput("");
  };

  const removeRegion = (idx: number) => {
    const next = rules.filter((_, i) => i !== idx);
    onChangeTemplate({ ...template, placeholders_json: next });
    setSelectedIdx(Math.max(0, Math.min(idx, next.length - 1)));
  };

  const saveFormatting = async () => {
    setSaving(true);
    onError("");
    try {
      await apiRequest(`/api/admin/templates/${template.id}/`, {
        method: "PATCH",
        body: JSON.stringify({ placeholders_json: rules }),
      });
      onSuccess("Saved 1:1 template fonts, regions, and positioning.");
      await onSaved();
    } catch (e: any) {
      onError(e?.message || "Failed to save template formatting.");
    } finally {
      setSaving(false);
    }
  };

  const fontChoices: string[] = Array.from(
    new Set([
      ...(previewResult?.available_fonts || availableFonts || []),
      ...rules.map((r) => String(r.font_family || "").trim()).filter(Boolean),
    ])
  );

  const canvasBgSrc =
    canvasBg === "generated" && previewResult?.preview_png_base64
      ? `data:image/png;base64,${previewResult.preview_png_base64}`
      : previewResult?.original_png_base64
      ? `data:image/png;base64,${previewResult.original_png_base64}`
      : previewResult?.preview_png_base64
      ? `data:image/png;base64,${previewResult.preview_png_base64}`
      : "";

  const selectedBox = selectedRule ? computeEffectiveBox(selectedRule, pageW, pageH) : null;
  const placePopoverBelow = selectedBox ? (selectedBox.boxY0 / pageH) < 0.42 : true;

  return (
    <div className="cms-box">
      <div className="cms-box-header">
        <span>
          1:1 Interactive Template Region &amp; Font Editor — {template.name}{" "}
          <span className="small fw-normal opacity-75">
            ({pageW.toFixed(0)} × {pageH.toFixed(0)} pt)
          </span>
        </span>
        <button type="button" className="btn btn-sm btn-light cms-btn" onClick={onClose}>
          Close
        </button>
      </div>
      <div className="cms-box-body bg-white">
        {/* Top Action & Stress Preset Bar */}
        <div className="mb-3 d-flex gap-2 flex-wrap align-items-center justify-content-between border-bottom pb-2">
          <div className="d-flex gap-2 flex-wrap align-items-center">
            <button
              type="button"
              className="btn btn-sm cms-btn btn-outline-primary"
              onClick={async () => {
                onError("");
                try {
                  const res = await apiRequest<{ results: any[] }>("/api/admin/master-records/?status=active&page_size=1");
                  const first = (res.results || [])[0];
                  if (!first) {
                    onError("No active Master Data student record found. Import a Master Workbook first or type custom sample values.");
                    return;
                  }
                  const yr = String(first.graduation_year || new Date().getFullYear());
                  onChangeSampleValues({
                    ...sampleValues,
                    STUDENT_NAME: first.full_name || "",
                    REGISTER_NUMBER: first.registration_number || "",
                    DEPARTMENT: first.department || "",
                    BATCH: first.batch_label || "",
                    GRADUATION_YEAR: yr,
                    CERTIFICATE_NUMBER: `${portalConfig.institution_code || "INST"}/${first.department || portalConfig.default_department_code || "GEN"}/${yr} 001`,
                  });
                } catch (ex: any) {
                  onError(ex?.message || "Failed to load Master Data sample.");
                }
              }}
            >
              Load Live Master Record
            </button>
            <button
              type="button"
              className="btn btn-sm cms-btn btn-outline-secondary"
              onClick={() => onChangeSampleValues({ ...sampleValues, STUDENT_NAME: "Li Wei", REGISTER_NUMBER: "REG001" })}
            >
              Short Layout
            </button>
            <button
              type="button"
              className="btn btn-sm cms-btn btn-outline-secondary"
              onClick={() =>
                onChangeSampleValues({
                  ...sampleValues,
                  STUDENT_NAME: "Thiruvengadam Balasubramanian Venkataramananathan — José",
                })
              }
            >
              Long Name Stress
            </button>
            <button
              type="button"
              className="btn btn-sm cms-btn cms-btn-primary"
              onClick={() => runPreview()}
              disabled={previewLoading}
            >
              {previewLoading ? <CmsInlineSpinner label="Rendering..." /> : "Render Live PDF Preview"}
            </button>
            <button
              type="button"
              className="btn btn-sm cms-btn cms-btn-success"
              onClick={saveFormatting}
              disabled={saving}
            >
              {saving ? <CmsInlineSpinner label="Saving..." /> : "Save Formatting"}
            </button>
          </div>

          <div className="d-flex gap-2 align-items-center flex-wrap">
            <div className="input-group input-group-sm" style={{ width: 250 }}>
              <input
                type="text"
                className="form-control"
                placeholder="New field key (e.g. GRADE)"
                aria-label="New placeholder field key"
                value={newKeyInput}
                onChange={(e) => setNewKeyInput(e.target.value)}
              />
              <button type="button" className="btn cms-btn btn-outline-primary" onClick={addRegion}>
                + Add Region
              </button>
            </div>
          </div>
        </div>

        {/* View Mode & Live Diagnostics */}
        <div className="d-flex flex-wrap gap-3 align-items-center justify-content-between mb-2">
          <div className="d-flex gap-1 align-items-center flex-wrap">
            <span className="small fw-semibold me-1">View:</span>
            {(
              [
                ["side_by_side", "1:1 Regions + Live Output"],
                ["original", "Interactive Template Regions"],
                ["generated", "Live Generated Output"],
              ] as const
            ).map(([mode, lbl]) => (
              <button
                key={mode}
                type="button"
                className={`btn btn-sm cms-btn ${canvasBg === mode ? "cms-btn-primary" : "btn-outline-secondary"}`}
                onClick={() => setCanvasBg(mode)}
              >
                {lbl}
              </button>
            ))}
            <label className="small ms-2 d-inline-flex align-items-center gap-1">
              <input type="checkbox" checked={showRegionBoxes} onChange={(e) => setShowRegionBoxes(e.target.checked)} />
              Show Region Boxes
            </label>
            <label className="small ms-2 d-inline-flex align-items-center gap-1">
              <input type="checkbox" checked={autoPreview} onChange={(e) => setAutoPreview(e.target.checked)} />
              Auto-Refresh 1:1 Preview
            </label>
          </div>
          {previewLoading && <CmsInlineSpinner label="Syncing 1:1 preview..." />}
        </div>

        {previewResult?.overflow_errors?.length > 0 && (
          <div className="alert alert-danger rounded-0 py-2 mb-2">
            {previewResult.overflow_errors.join(" ")}
          </div>
        )}
        {previewResult?.overlap_warnings?.length > 0 && (
          <div className="alert alert-warning rounded-0 py-2 mb-2">
            <strong>Overlap Detected:</strong> {previewResult.overlap_warnings.join(" ")}
          </div>
        )}
        {previewResult?.font_substitutions?.length > 0 && (
          <div className="alert alert-info rounded-0 py-1 small mb-2">
            <strong>Font Substitute Notice:</strong>{" "}
            {previewResult.font_substitutions.map((s: any) => `${s.key}: ${s.requested} -> ${s.actual}`).join("; ")}
          </div>
        )}

        {/* Selected Region Direct Editor Bar (always reachable cleanly on canvas or mobile) */}
        {selectedRule && safeSelectedIdx >= 0 && (
          <div className="border bg-white p-2 mb-3" style={{ borderColor: "#3C8DBC", borderWidth: 1 }}>
            <div className="d-flex flex-wrap justify-content-between align-items-center gap-2 mb-2">
              <div className="d-flex align-items-center gap-2 flex-wrap">
                <span className="badge rounded-0" style={{ backgroundColor: "#3C8DBC" }}>
                  Active Region
                </span>
                <code className="fw-bold">{`{{${selectedRule.key}}}`}</code>
                <span className="small text-muted">
                  Click or drag any box directly on the template below for 1:1 placement
                </span>
              </div>
              <button
                type="button"
                className="btn btn-sm btn-outline-danger cms-btn"
                onClick={() => removeRegion(safeSelectedIdx)}
              >
                Remove Region
              </button>
            </div>

            <div className="row g-2 align-items-end">
              <div className="col-12 col-sm-6 col-md-3 col-xl-2">
                <label className="form-label small fw-semibold mb-1">Font Family</label>
                {customFontMode[safeSelectedIdx] ? (
                  <div className="input-group input-group-sm">
                    <input
                      className="form-control"
                      value={selectedRule.font_family || ""}
                      onChange={(e) => updateRule(safeSelectedIdx, { font_family: e.target.value })}
                      placeholder="Custom font name"
                    />
                    <button
                      type="button"
                      className="btn btn-outline-secondary"
                      onClick={() => setCustomFontMode({ ...customFontMode, [safeSelectedIdx]: false })}
                    >
                      List
                    </button>
                  </div>
                ) : (
                  <select
                    aria-label="Region Font Family"
                    className="form-select form-select-sm"
                    value={fontChoices.includes(selectedRule.font_family || "") ? selectedRule.font_family : "__custom__"}
                    onChange={(e) => {
                      if (e.target.value === "__custom__") {
                        setCustomFontMode({ ...customFontMode, [safeSelectedIdx]: true });
                      } else {
                        updateRule(safeSelectedIdx, { font_family: e.target.value });
                      }
                    }}
                  >
                    {fontChoices.map((f) => (
                      <option key={f} value={f}>
                        {f}
                      </option>
                    ))}
                    <option value="__custom__">+ Enter Custom Font Name...</option>
                  </select>
                )}
              </div>

              <div className="col-6 col-sm-3 col-md-2 col-xl-1">
                <label className="form-label small fw-semibold mb-1">Size (pt)</label>
                <input
                  type="number"
                  step="0.5"
                  min={4}
                  max={140}
                  className="form-control form-control-sm"
                  value={selectedRule.font_size ?? 18}
                  onChange={(e) => updateRule(safeSelectedIdx, { font_size: Number(e.target.value) })}
                />
              </div>

              <div className="col-6 col-sm-3 col-md-2 col-xl-1">
                <label className="form-label small fw-semibold mb-1">Min (pt)</label>
                <input
                  type="number"
                  step="0.5"
                  min={4}
                  max={72}
                  className="form-control form-control-sm"
                  value={selectedRule.min_font_size ?? 6}
                  onChange={(e) => updateRule(safeSelectedIdx, { min_font_size: Number(e.target.value) })}
                />
              </div>

              <div className="col-6 col-sm-3 col-md-1">
                <label className="form-label small fw-semibold mb-1">Color</label>
                <input
                  type="color"
                  className="form-control form-control-color form-control-sm w-100"
                  value={selectedRule.color_hex || "#111827"}
                  onChange={(e) => updateRule(safeSelectedIdx, { color_hex: e.target.value })}
                />
              </div>

              <div className="col-6 col-sm-3 col-md-2 col-xl-1">
                <label className="form-label small fw-semibold mb-1">Align</label>
                <select
                  className="form-select form-select-sm"
                  value={selectedRule.align || "center"}
                  onChange={(e) => updateRule(safeSelectedIdx, { align: e.target.value })}
                >
                  <option value="left">Left</option>
                  <option value="center">Center</option>
                  <option value="right">Right</option>
                </select>
              </div>

              <div className="col-6 col-sm-3 col-md-2 col-xl-1">
                <label className="form-label small fw-semibold mb-1">V-Align</label>
                <select
                  className="form-select form-select-sm"
                  value={selectedRule.vertical_align || "baseline"}
                  onChange={(e) => updateRule(safeSelectedIdx, { vertical_align: e.target.value })}
                >
                  <option value="baseline">Baseline</option>
                  <option value="middle">Middle</option>
                  <option value="top">Top</option>
                </select>
              </div>

              <div className="col-6 col-sm-3 col-md-2 col-xl-1">
                <label className="form-label small fw-semibold mb-1">X0 (pt)</label>
                <input
                  type="number"
                  step="0.5"
                  className="form-control form-control-sm"
                  value={selectedRule.x0 ?? 0}
                  onChange={(e) => {
                    const nx0 = Number(e.target.value);
                    const spanW = Math.max(20, Number(selectedRule.x1 ?? 240) - Number(selectedRule.x0 ?? 0));
                    updateRule(safeSelectedIdx, { x0: nx0, x1: Math.round((nx0 + spanW) * 10) / 10 });
                  }}
                />
              </div>

              <div className="col-6 col-sm-3 col-md-2 col-xl-1">
                <label className="form-label small fw-semibold mb-1">Baseline Y</label>
                <input
                  type="number"
                  step="0.5"
                  className="form-control form-control-sm"
                  value={selectedRule.baseline_y ?? 200}
                  onChange={(e) => moveRuleVerticallyToBaseline(safeSelectedIdx, Number(e.target.value))}
                />
              </div>

              <div className="col-6 col-sm-3 col-md-2 col-xl-1">
                <label className="form-label small fw-semibold mb-1">Width (pt)</label>
                <input
                  type="number"
                  step="1"
                  className="form-control form-control-sm"
                  value={selectedRule.available_width ?? Math.round((selectedRule.x1 ?? 240) - (selectedRule.x0 ?? 0))}
                  onChange={(e) => updateWidthAligned(safeSelectedIdx, Number(e.target.value))}
                />
              </div>

              <div className="col-12 col-md-3 d-flex flex-wrap gap-2 pb-1 small">
                <label className="d-inline-flex align-items-center gap-1">
                  <input
                    type="checkbox"
                    checked={!!selectedRule.bold}
                    onChange={(e) => updateRule(safeSelectedIdx, { bold: e.target.checked })}
                  />
                  Bold
                </label>
                <label className="d-inline-flex align-items-center gap-1">
                  <input
                    type="checkbox"
                    checked={!!selectedRule.italic}
                    onChange={(e) => updateRule(safeSelectedIdx, { italic: e.target.checked })}
                  />
                  Italic
                </label>
                <label className="d-inline-flex align-items-center gap-1">
                  <input
                    type="checkbox"
                    checked={!!selectedRule.underline}
                    onChange={(e) => updateRule(safeSelectedIdx, { underline: e.target.checked })}
                  />
                  Underline
                </label>
                <label className="d-inline-flex align-items-center gap-1">
                  <input
                    type="checkbox"
                    checked={!!selectedRule.multiline}
                    onChange={(e) => updateRule(safeSelectedIdx, { multiline: e.target.checked })}
                  />
                  Wrap
                </label>
                <label
                  className="d-inline-flex align-items-center gap-1"
                  title="Apply this region's font & color across surrounding static text on the same inline sentence"
                >
                  <input
                    type="checkbox"
                    checked={!!selectedRule.apply_style_to_line}
                    onChange={(e) => updateRule(safeSelectedIdx, { apply_style_to_line: e.target.checked })}
                  />
                  Apply to Line
                </label>
              </div>
            </div>
          </div>
        )}

        {/* 1:1 Interactive Canvas + Generated Preview Side-by-Side */}
        <div className="row g-3 mb-3">
          {(canvasBg === "original" || canvasBg === "side_by_side") && (
            <div className={canvasBg === "side_by_side" ? "col-12 col-xl-6" : "col-12"}>
              <div className="small fw-semibold mb-1 d-flex justify-content-between">
                <span>1:1 Interactive Template Regions (Click or Drag Directly on Page)</span>
                <span className="text-muted fw-normal">Exact {pageW.toFixed(1)} × {pageH.toFixed(1)} pt</span>
              </div>
              <div
                ref={canvasRef}
                className="position-relative border bg-white user-select-none"
                style={{
                  width: "100%",
                  aspectRatio: `${pageW} / ${pageH}`,
                  overflow: "visible",
                }}
              >
                {canvasBgSrc ? (
                  <img
                    src={canvasBgSrc}
                    alt="Template 1:1 Canvas"
                    className="w-100 h-100 d-block"
                    style={{ objectFit: "fill", pointerEvents: "none" }}
                    draggable={false}
                  />
                ) : (
                  <div className="w-100 h-100 d-flex align-items-center justify-content-center text-muted small">
                    Loading template canvas...
                  </div>
                )}

                {showRegionBoxes &&
                  rules.map((r, idx) => {
                    const b = computeEffectiveBox(r, pageW, pageH);
                    const leftPct = (b.effX0 / pageW) * 100;
                    const topPct = (b.boxY0 / pageH) * 100;
                    const widthPct = Math.max(1.5, ((b.effX1 - b.effX0) / pageW) * 100);
                    const heightPct = Math.max(1.8, ((b.boxY1 - b.boxY0) / pageH) * 100);
                    const baseRatioPct = Math.max(
                      0,
                      Math.min(100, ((b.baseY - b.boxY0) / Math.max(1, b.boxY1 - b.boxY0)) * 100)
                    );
                    const isSel = idx === safeSelectedIdx;

                    return (
                      <div
                        key={r.rule_id || `${r.key}-${idx}`}
                        role="button"
                        tabIndex={0}
                        onPointerDown={(e) => {
                          e.stopPropagation();
                          setSelectedIdx(idx);
                          dragRef.current = {
                            idx,
                            mode: "move",
                            startClientX: e.clientX,
                            startClientY: e.clientY,
                            origRule: { ...r },
                          };
                        }}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") setSelectedIdx(idx);
                        }}
                        title={`${r.key} (${r.font_family || "Default"}, ${r.font_size || 18}pt)`}
                        style={{
                          position: "absolute",
                          left: `${leftPct}%`,
                          top: `${topPct}%`,
                          width: `${widthPct}%`,
                          height: `${heightPct}%`,
                          border: isSel ? "2px solid #3C8DBC" : "1px dashed #3C8DBC",
                          backgroundColor: isSel ? "rgba(60, 141, 188, 0.12)" : "rgba(60, 141, 188, 0.05)",
                          cursor: "move",
                          boxSizing: "border-box",
                          zIndex: isSel ? 20 : 10,
                        }}
                      >
                        {/* Baseline alignment guide */}
                        {isSel && (
                          <div
                            style={{
                              position: "absolute",
                              left: 0,
                              right: 0,
                              top: `${baseRatioPct}%`,
                              borderTop: "1px dotted #d97706",
                              pointerEvents: "none",
                            }}
                          />
                        )}

                        {/* Compact in-region tag showing field + current font directly on template */}
                        <div
                          style={{
                            position: "absolute",
                            left: 0,
                            top: -17,
                            backgroundColor: isSel ? "#3C8DBC" : "rgba(255,255,255,0.92)",
                            color: isSel ? "#ffffff" : "#1f2937",
                            border: isSel ? "none" : "1px solid #d1d5db",
                            fontSize: 10,
                            lineHeight: "14px",
                            padding: "1px 4px",
                            whiteSpace: "nowrap",
                            pointerEvents: "none",
                          }}
                        >
                          {r.key} · {r.font_family || "Default"} {r.font_size ?? 18}pt
                        </div>

                        {/* Right-edge drag handle to resize available width */}
                        {isSel && (
                          <div
                            title="Drag horizontally to resize region width"
                            onPointerDown={(e) => {
                              e.stopPropagation();
                              dragRef.current = {
                                idx,
                                mode: "resize-right",
                                startClientX: e.clientX,
                                startClientY: e.clientY,
                                origRule: { ...r },
                              };
                            }}
                            style={{
                              position: "absolute",
                              right: -4,
                              top: "20%",
                              width: 8,
                              height: "60%",
                              backgroundColor: "#3C8DBC",
                              cursor: "ew-resize",
                            }}
                          />
                        )}

                        {/* Direct in-canvas font & size quick-popover right on the active region */}
                        {isSel && (
                          <div
                            onPointerDown={(e) => e.stopPropagation()}
                            className="bg-white border shadow-sm p-1 d-flex gap-1 align-items-center"
                            style={{
                              position: "absolute",
                              left: leftPct > 55 ? "auto" : 0,
                              right: leftPct > 55 ? 0 : "auto",
                              ...(placePopoverBelow ? { top: "100%", marginTop: 4 } : { bottom: "100%", marginBottom: 20 }),
                              zIndex: 40,
                              minWidth: 220,
                              maxWidth: "calc(100vw - 32px)",
                              borderColor: "#3C8DBC",
                              cursor: "default",
                            }}
                          >
                            <select
                              aria-label="In-Region Font Selector"
                              className="form-select form-select-sm py-0"
                              style={{ fontSize: 11, height: 24, maxWidth: 155 }}
                              value={fontChoices.includes(r.font_family || "") ? r.font_family : ""}
                              onChange={(e) => {
                                if (e.target.value) updateRule(idx, { font_family: e.target.value });
                              }}
                            >
                              {!fontChoices.includes(r.font_family || "") && (
                                <option value="">{r.font_family || "Select Font"}</option>
                              )}
                              {fontChoices.map((f) => (
                                <option key={f} value={f}>
                                  {f}
                                </option>
                              ))}
                            </select>
                            <input
                              type="number"
                              step="0.5"
                              min={4}
                              max={140}
                              title="Font Size (pt)"
                              className="form-control form-control-sm py-0 px-1"
                              style={{ fontSize: 11, width: 52, height: 24 }}
                              value={r.font_size ?? 18}
                              onChange={(e) => updateRule(idx, { font_size: Number(e.target.value) })}
                            />
                            <input
                              type="color"
                              title="Color"
                              className="form-control form-control-color form-control-sm p-0"
                              style={{ width: 24, height: 24 }}
                              value={r.color_hex || "#111827"}
                              onChange={(e) => updateRule(idx, { color_hex: e.target.value })}
                            />
                          </div>
                        )}
                      </div>
                    );
                  })}
              </div>
            </div>
          )}

          {(canvasBg === "generated" || canvasBg === "side_by_side") && (
            <div className={canvasBg === "side_by_side" ? "col-12 col-xl-6" : "col-12"}>
              <div className="small fw-semibold mb-1 d-flex justify-content-between align-items-center">
                <span>Generated 1:1 Output Preview</span>
                <span className={`badge ${previewResult?.fixed_elements_preserved !== false ? "bg-success" : "bg-danger"}`}>
                  {previewResult?.fixed_elements_preserved !== false ? "Fixed Artwork Intact" : "Artwork Mismatch"}
                </span>
              </div>
              {previewResult?.preview_png_base64 ? (
                <div
                  className="border bg-white"
                  style={{ width: "100%", aspectRatio: `${pageW} / ${pageH}` }}
                >
                  <img
                    src={`data:image/png;base64,${previewResult.preview_png_base64}`}
                    alt="Live Generated Certificate 1:1 Preview"
                    className="w-100 h-100 d-block"
                    style={{ objectFit: "fill" }}
                  />
                </div>
              ) : (
                <div className="p-4 border text-center text-muted bg-light">
                  Generating 1:1 PDF preview...
                </div>
              )}
              {previewResult?.chosen_font_sizes && (
                <div className="small mt-1 text-muted">
                  Rendered Sizes:{" "}
                  {Object.entries(previewResult.chosen_font_sizes)
                    .map(([k, v]) => `${k}: ${v}pt`)
                    .join(" | ")}
                </div>
              )}
            </div>
          )}
        </div>

        {/* All Regions Sample Data & Batch Inspector Table */}
        <div className="table-responsive">
          <table className="cms-data-table">
            <thead>
              <tr>
                <th>Region / Placeholder</th>
                <th>Sample Test Value</th>
                <th>Font</th>
                <th>Size (pt)</th>
                <th>Box (X0, Baseline Y, Width)</th>
                <th>Align</th>
              </tr>
            </thead>
            <tbody>
              {rules.map((p, idx) => (
                <tr
                  key={p.rule_id || idx}
                  className={idx === safeSelectedIdx ? "table-primary" : ""}
                  onClick={() => setSelectedIdx(idx)}
                  style={{ cursor: "pointer" }}
                >
                  <td>
                    <code>{`{{${p.key}}}`}</code>
                  </td>
                  <td>
                    <input
                      className="form-control form-control-sm"
                      placeholder="Sample value"
                      value={sampleValues[p.key] ?? ""}
                      onChange={(e) => onChangeSampleValues({ ...sampleValues, [p.key]: e.target.value })}
                    />
                  </td>
                  <td>
                    <select
                      className="form-select form-select-sm"
                      value={fontChoices.includes(p.font_family || "") ? p.font_family : ""}
                      onChange={(e) => updateRule(idx, { font_family: e.target.value })}
                    >
                      {!fontChoices.includes(p.font_family || "") && (
                        <option value="">{p.font_family || "Select"}</option>
                      )}
                      {fontChoices.map((f) => (
                        <option key={f} value={f}>
                          {f}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td style={{ width: 90 }}>
                    <input
                      type="number"
                      step="0.5"
                      className="form-control form-control-sm"
                      value={p.font_size ?? 18}
                      onChange={(e) => updateRule(idx, { font_size: Number(e.target.value) })}
                    />
                  </td>
                  <td className="small text-muted">
                    X:{Number(p.x0 ?? 0).toFixed(1)}, Y:{Number(p.baseline_y ?? 0).toFixed(1)}, W:
                    {Number(p.available_width ?? (Number(p.x1 ?? 0) - Number(p.x0 ?? 0))).toFixed(1)}
                  </td>
                  <td style={{ width: 100 }}>
                    <select
                      className="form-select form-select-sm"
                      value={p.align || "center"}
                      onChange={(e) => updateRule(idx, { align: e.target.value })}
                    >
                      <option value="left">Left</option>
                      <option value="center">Center</option>
                      <option value="right">Right</option>
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
};
