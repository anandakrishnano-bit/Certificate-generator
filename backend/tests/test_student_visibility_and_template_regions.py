import io
from pathlib import Path

import fitz
import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.certificates.pdf_service import (
    inspect_and_store_template,
    list_available_font_families,
    render_template_pdf_bytes,
)
from apps.masterdata.models import CertificateField, MasterWorkbook
from tests.helpers import create_mfa_admin


def _excel_bytes_multi_sheet() -> bytes:
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "SheetOne"
    ws1.append(["Register Number", "Student Name", "Department", "Email", "CGPA", "Fee Paid", "Batch"])
    ws1.append(["9925009001", "Aarav Nair", "CSE", "aarav@example.edu", "9.1", "Yes", "2023-2027"])
    ws2 = wb.create_sheet("SheetTwo")
    ws2.append(["Register Number", "Student Name", "Hackathon Role", "Internship Days"])
    ws2.append(["9925009001", "Aarav Nair", "Winner", "24"])
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


@pytest.mark.django_db
def test_student_dashboard_hides_all_by_default_and_honors_admin_upload_selection():
    admin, _ = create_mfa_admin("adm_vis", "StrongAdm!2026", full_name="Admin Vis")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # Step 1: Upload workbook -> check default columns endpoint across both sheets
    xl = _excel_bytes_multi_sheet()
    up = c_adm.post("/api/admin/workbooks/", {"file": SimpleUploadedFile("students.xlsx", xl)}, format="multipart")
    assert up.status_code == 201
    wb_id = up.json()["workbook"]["id"]
    assert up.json()["workbook"]["columns"]
    assert all(col["visible_to_student"] is False for col in up.json()["workbook"]["columns"])

    cols_s2 = c_adm.get(f"/api/admin/workbooks/{wb_id}/columns/?sheet=SheetTwo")
    assert cols_s2.status_code == 200
    assert [c["column_name"] for c in cols_s2.json()["columns"]] == [
        "Register Number",
        "Student Name",
        "Hackathon Role",
        "Internship Days",
    ]

    # Step 2: Import with default empty selection -> ALL fields hidden from Student Dashboard
    imp_default = c_adm.post(
        f"/api/admin/workbooks/{wb_id}/import/",
        {"sheet_name": "SheetOne", "student_visible_columns": []},
        format="json",
    )
    assert imp_default.status_code == 200
    assert imp_default.json()["valid_rows"] == 1
    assert CertificateField.objects.filter(visible_to_student=True).count() == 0

    stu = User.objects.create_user(
        username="9925009001",
        registration_number="9925009001",
        full_name="Aarav Nair",
        department="CSE",
        email="aarav@example.edu",
        role=UserRole.STUDENT,
    )
    c_stu = APIClient()
    c_stu.force_authenticate(user=stu)

    prof0 = c_stu.get("/api/student/profile/").json()
    assert prof0["fields"] == []
    assert prof0["visible_field_keys"] == []
    assert prof0["department"] == ""
    assert prof0["email"] == ""
    assert prof0["full_name"] == ""
    assert prof0["registration_number"] == ""
    assert prof0["batch_label"] == ""

    # Step 3: Re-import / configure explicitly allowing ONLY Student Name & Department
    imp_sel = c_adm.post(
        f"/api/admin/workbooks/{wb_id}/import/",
        {"sheet_name": "SheetOne", "student_visible_columns": ["Student Name", "Department"]},
        format="json",
    )
    assert imp_sel.status_code == 200
    prof1 = c_stu.get("/api/student/profile/").json()
    shown_keys = {f["key"] for f in prof1["fields"]}
    assert shown_keys == {"STUDENT_NAME", "DEPARTMENT"}
    assert prof1["full_name"] == "Aarav Nair"
    assert prof1["department"] == "CSE"
    assert prof1["email"] == ""
    assert prof1["batch_label"] == ""

    # Step 4: Admin can also bulk-hide all or toggle later in Certificate Fields
    bulk_hide = c_adm.patch("/api/admin/fields/", {"visible_to_student": False}, format="json")
    assert bulk_hide.status_code == 200
    assert c_stu.get("/api/student/profile/").json()["fields"] == []


@pytest.mark.django_db
def test_template_region_font_edit_and_1_to_1_positioning_sync():
    admin, _ = create_mfa_admin("adm_tpl_edit", "StrongAdm!2026", full_name="Admin Tpl")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    fonts_dir = Path(__file__).resolve().parents[1] / "assets" / "fonts"
    cg = fitz.Font(fontfile=str(fonts_dir / "CormorantGaramond-Regular.ttf"))
    doc = fitz.open()
    page = doc.new_page(width=841.89, height=595.28)
    tw = fitz.TextWriter(page.rect)
    tw.append(fitz.Point(300.0, 260.0), "{{STUDENT_NAME}}", font=cg, fontsize=28.0)
    tw.append(fitz.Point(340.0, 310.0), "({{REGISTER_NUMBER}})", font=cg, fontsize=14.0)
    tw.write_text(page, color=(0.1, 0.1, 0.1))
    pdf_raw = doc.tobytes()
    doc.close()

    up = c_adm.post(
        "/api/admin/templates/",
        {"file": SimpleUploadedFile("region_edit.pdf", pdf_raw), "name": "Region Edit Tpl"},
        format="multipart",
    )
    assert up.status_code == 201
    tpl_data = up.json()["template"]
    assert tpl_data["page_width_pt"] == pytest.approx(841.89, abs=0.2)
    assert tpl_data["page_height_pt"] == pytest.approx(595.28, abs=0.2)
    assert "Great Vibes" in up.json()["available_fonts"]
    assert "Cormorant Garamond" in up.json()["available_fonts"]
    assert "Montserrat" in list_available_font_families()

    # Edit STUDENT_NAME font & position directly (+80pt horizontal, +40pt vertical) and switch REGISTER_NUMBER font to Montserrat
    rules = tpl_data["placeholders_json"]
    for r in rules:
        if r["key"] == "STUDENT_NAME":
            r["font_family"] = "Montserrat"
            r["font_size"] = 32.0
            r["x0"] = float(r["x0"]) + 80.0
            r["x1"] = float(r["x1"]) + 80.0
            r["baseline_y"] = float(r["baseline_y"]) + 40.0
            r["y0"] = float(r["y0"]) + 40.0
            r["y1"] = float(r["y1"]) + 40.0
            r["color_hex"] = "#3c8dbc"
        elif r["key"] == "REGISTER_NUMBER":
            r["font_family"] = "Montserrat"
            r["x0"] = float(r["x0"]) + 60.0
            r["x1"] = float(r["x1"]) + 60.0

    saved = c_adm.patch(
        f"/api/admin/templates/{tpl_data['id']}/",
        {"placeholders_json": rules},
        format="json",
    )
    assert saved.status_code == 200

    prev = c_adm.post(
        f"/api/admin/templates/{tpl_data['id']}/preview/",
        {"placeholders_json": rules, "values": {"STUDENT_NAME": "Aarav Nair", "REGISTER_NUMBER": "9925009001"}},
        format="json",
    )
    assert prev.status_code == 200
    pj = prev.json()
    assert pj["can_generate"] is True
    assert pj["font_substitutions"] == []
    assert pj["page_width_pt"] == pytest.approx(841.89, abs=0.2)

    from apps.certificates.models import CertificateTemplate

    tpl_obj = CertificateTemplate.objects.get(id=tpl_data["id"])
    rendered, _, ov, diag = render_template_pdf_bytes(
        tpl_obj,
        {"STUDENT_NAME": "Aarav Nair", "REGISTER_NUMBER": "9925009001"},
        fail_on_overflow=True,
        return_diagnostics=True,
    )
    assert ov == []
    assert diag["font_substitutions"] == []
    out_doc = fitz.open(stream=rendered, filetype="pdf")
    try:
        spans = [
            (s.get("text", ""), s.get("font", ""), s["origin"])
            for b in out_doc[0].get_text("dict").get("blocks", [])
            for l in b.get("lines", [])
            for s in l.get("spans", [])
        ]
        name_span = next(sp for sp in spans if "Aarav Nair" in sp[0])
        assert "Montserrat" in name_span[1]
        assert name_span[2][1] == pytest.approx(300.0, abs=1.0)  # 260 + 40 moved baseline!
        reg_span = next(sp for sp in spans if "9925009001" in sp[0])
        assert "Montserrat" in reg_span[1]
        assert reg_span[0].startswith("(") and reg_span[0].endswith(")")
        assert reg_span[2][0] > 380.0  # Moved right by +60pt cleanly!
    finally:
        out_doc.close()
