"""Tests for automatic header-row detection, synonym normalization, and content-based column inference."""

from __future__ import annotations

import io
import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.masterdata.models import CertificateField, MasterWorkbook, StudentMasterRecord
from tests.helpers import create_mfa_admin


def _excel_bytes(rows: list[list], sheet_name: str = "Sheet1") -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.django_db
def test_autodetects_non_default_headers_and_shifted_header_row_on_clean_db() -> None:
    """Workbooks with title banners, blank rows, and non-default headers auto-map cleanly on a 0-field DB."""
    assert CertificateField.objects.count() == 0

    admin, _ = create_mfa_admin(username="adm_xl_auto", password="Password123!")
    client = APIClient()
    client.force_authenticate(user=admin)

    # Scenario 1: Row 1 is title banner, Row 2 is empty, Row 3 has punctuated/synonym headers
    xl1 = _excel_bytes(
        [
            ["Institutional Semester Master Roster"],
            [],
            ["HT No.", "Candidate's Name", "Stream", "E-Mail ID", "YOP", "Fee Paid"],
            ["9925009801", "Diya Menon", "CSE", "diya.801@student.example.edu", 2029, "Yes"],
            ["9925009802", "Rohan Kulkarni", "ECE", "rohan.802@student.example.edu", 2029, "No"],
        ],
        sheet_name="Roster",
    )
    up1 = client.post(
        "/api/admin/workbooks/",
        {"file": SimpleUploadedFile("shifted_synonym.xlsx", xl1)},
        format="multipart",
    )
    assert up1.status_code == 201, up1.json()
    wb1_id = up1.json()["workbook"]["id"]
    assert up1.json()["workbook"]["detected_headers"] == ["HT No.", "Candidate's Name", "Stream", "E-Mail ID", "YOP", "Fee Paid"]

    imp1 = client.post(f"/api/admin/workbooks/{wb1_id}/import/", {"sheet_name": "Roster"}, format="json")
    assert imp1.status_code == 200, imp1.json()
    body1 = imp1.json()
    assert body1["header_row_number"] == 3
    assert body1["valid_rows"] == 2
    assert body1["auto_mapped_standard_fields"]["REGISTER_NUMBER"] == "HT No."
    assert body1["auto_mapped_standard_fields"]["STUDENT_NAME"] == "Candidate's Name"
    assert body1["auto_mapped_standard_fields"]["DEPARTMENT"] == "Stream"
    assert body1["auto_mapped_standard_fields"]["STUDENT_EMAIL"] == "E-Mail ID"
    assert body1["auto_mapped_standard_fields"]["GRADUATION_YEAR"] == "YOP"

    rec1 = StudentMasterRecord.objects.get(registration_number="9925009801")
    assert rec1.full_name == "Diya Menon"
    assert rec1.department == "CSE"
    assert rec1.email == "diya.801@student.example.edu"
    assert rec1.graduation_year == 2029
    assert rec1.raw_columns["Fee Paid"] == "Yes"


@pytest.mark.django_db
def test_autodetects_completely_custom_unseen_headers_by_cell_content() -> None:
    """When column names give no keyword clue, content inference still resolves core student columns accurately."""
    CertificateField.objects.all().delete()
    admin, _ = create_mfa_admin(username="adm_xl_content", password="Password123!")
    client = APIClient()
    client.force_authenticate(user=admin)

    # Completely unfamiliar headers with realistic cell patterns alongside a phone number column
    xl_unknown = _excel_bytes(
        [
            ["Col_1", "Col_2", "Col_3", "Col_4", "Col_5", "Phone Number"],
            ["9925009901", "Vikram Desai", "CSE", "2025-2029", "vikram.901@example.edu", "9000010001"],
            ["9925009902", "Nivetha Iyer", "MECH", "2025-2029", "nivetha.902@example.edu", "9000010002"],
            ["9925009903", "Farhan Khan", "AI&DS", "2025-2029", "farhan.903@example.edu", "9000010003"],
        ],
        sheet_name="CustomCols",
    )
    up = client.post(
        "/api/admin/workbooks/",
        {"file": SimpleUploadedFile("cryptic_cols.xlsx", xl_unknown)},
        format="multipart",
    )
    assert up.status_code == 201
    wb_id = up.json()["workbook"]["id"]

    imp = client.post(f"/api/admin/workbooks/{wb_id}/import/", {"sheet_name": "CustomCols"}, format="json")
    assert imp.status_code == 200, imp.json()
    body = imp.json()
    assert body["valid_rows"] == 3
    assert body["auto_mapped_standard_fields"]["REGISTER_NUMBER"] == "Col_1"
    assert body["auto_mapped_standard_fields"]["STUDENT_NAME"] == "Col_2"
    assert body["auto_mapped_standard_fields"]["DEPARTMENT"] == "Col_3"
    assert body["auto_mapped_standard_fields"]["BATCH"] == "Col_4"
    assert body["auto_mapped_standard_fields"]["STUDENT_EMAIL"] == "Col_5"

    rec = StudentMasterRecord.objects.get(registration_number="9925009902")
    assert rec.full_name == "Nivetha Iyer"
    assert rec.department == "MECH"
    assert rec.batch_label == "2025-2029"
    assert rec.raw_columns["Phone Number"] == "9000010002"

    # Negative guard: sheet genuinely missing ID & name columns still flags missing registration/name rows
    xl_bad = _excel_bytes([["Section", "Fee Paid"], ["A", "Yes"], ["B", "No"]], sheet_name="BadSheet")
    up_bad = client.post("/api/admin/workbooks/", {"file": SimpleUploadedFile("bad_cols.xlsx", xl_bad)}, format="multipart")
    imp_bad = client.post(f"/api/admin/workbooks/{up_bad.json()['workbook']['id']}/import/", {"sheet_name": "BadSheet"}, format="json")
    assert imp_bad.status_code == 200
    assert imp_bad.json()["valid_rows"] == 0
    assert imp_bad.json()["missing_field_rows"] == 2
