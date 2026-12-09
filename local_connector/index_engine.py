"""High-performance local SQLite index for large master Excel workbooks.

Preserves the original Excel workbook untouched, supports 100k+ rows,
preserves leading zeros in register numbers, supports Unicode names,
and handles duplicate or missing records safely.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import msoffcrypto
import openpyxl


def normalize_reg_no(value: Any) -> str:
    """Normalize register number while strictly preserving leading zeros."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value)).strip()
    return str(value).strip()


def normalize_name(value: Any) -> str:
    """Normalize Unicode name and harmless whitespace/case variations."""
    if value is None:
        return ""
    s = unicodedata.normalize("NFKC", str(value))
    s = re.sub(r"\s+", " ", s).strip().casefold()
    return s


def cell_to_str(val: Any) -> str:
    """Convert an Excel cell value to display string without stripping leading zeros."""
    if val is None:
        return ""
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return unicodedata.normalize("NFKC", str(val)).strip()


def normalize_col_key(header: str) -> str:
    key = re.sub(r"[^A-Za-z0-9]+", "_", header.strip()).strip("_").upper()
    return key[:80] or "COLUMN"


_STANDARD_ALIASES = {
    "student name": "STUDENT_NAME",
    "name": "STUDENT_NAME",
    "full name": "STUDENT_NAME",
    "name of the student": "STUDENT_NAME",
    "register number": "REGISTER_NUMBER",
    "reg no": "REGISTER_NUMBER",
    "reg_no": "REGISTER_NUMBER",
    "registration number": "REGISTER_NUMBER",
    "department": "DEPARTMENT",
    "dept": "DEPARTMENT",
    "branch": "DEPARTMENT",
    "email": "STUDENT_EMAIL",
    "student email": "STUDENT_EMAIL",
    "mobile": "MOBILE_NUMBER",
    "mobile number": "MOBILE_NUMBER",
    "phone": "MOBILE_NUMBER",
    "fees paid": "FEES_PAID",
    "fee paid": "FEES_PAID",
    "attendance": "ATTENDANCE",
    "batch": "BATCH",
}


class LocalExcelIndex:
    """Local SQLite index built from the administrator's master Excel workbook."""

    def __init__(self, excel_path: str | Path, index_db_path: str | Path | None = None):
        self.excel_path = Path(excel_path)
        if index_db_path is None:
            self.index_db_path = self.excel_path.with_suffix(".unicert_index.sqlite3")
        else:
            self.index_db_path = Path(index_db_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.index_db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_schema(self, conn: sqlite3.Connection) -> None:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS index_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS student_records (
                row_num INTEGER NOT NULL,
                reg_no TEXT NOT NULL,
                reg_no_key TEXT NOT NULL,
                full_name TEXT NOT NULL,
                full_name_norm TEXT NOT NULL,
                department TEXT NOT NULL,
                department_norm TEXT NOT NULL,
                batch TEXT NOT NULL,
                email TEXT NOT NULL,
                mobile TEXT NOT NULL,
                fields_json TEXT NOT NULL,
                is_duplicate INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_sr_reg_key ON student_records(reg_no_key);
            CREATE INDEX IF NOT EXISTS idx_sr_dept_norm ON student_records(department_norm, reg_no_key);
            CREATE TABLE IF NOT EXISTS index_issues (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                row_num INTEGER,
                issue_type TEXT NOT NULL,
                reg_no TEXT,
                detail TEXT NOT NULL
            );
            """
        )

    def _open_excel(self, password: str | None = None) -> tuple[openpyxl.Workbook, str]:
        if not self.excel_path.exists():
            raise FileNotFoundError(f"Master workbook not found: {self.excel_path}")
        raw_bytes = self.excel_path.read_bytes()
        sha256 = hashlib.sha256(raw_bytes).hexdigest()
        bio = io.BytesIO(raw_bytes)
        office = msoffcrypto.OfficeFile(bio)
        if office.is_encrypted():
            if not password:
                raise ValueError("Master workbook is password-protected; provide password.")
            dec = io.BytesIO()
            office.load_key(password=password)
            office.decrypt(dec)
            dec.seek(0)
            wb = openpyxl.load_workbook(dec, read_only=True, data_only=True)
        else:
            bio.seek(0)
            wb = openpyxl.load_workbook(bio, read_only=True, data_only=True)
        return wb, sha256

    def rebuild_index(self, sheet_name: str | None = None, password: str | None = None) -> dict[str, Any]:
        """Rebuild the local SQLite index from the authoritative Excel workbook without modifying it."""
        wb, sha256 = self._open_excel(password=password)
        try:
            target_sheet = sheet_name or (wb.sheetnames[0] if wb.sheetnames else "")
            if not target_sheet or target_sheet not in wb.sheetnames:
                raise ValueError(f"Worksheet '{target_sheet}' not found.")
            ws = wb[target_sheet]
            rows_iter = ws.iter_rows(values_only=True)
            hdr_row = next(rows_iter, None)
            if not hdr_row:
                raise ValueError(f"Worksheet '{target_sheet}' is empty.")

            headers = [cell_to_str(c) or f"Column_{i + 1}" for i, c in enumerate(hdr_row)]
            key_map = []
            for h in headers:
                canonical = _STANDARD_ALIASES.get(h.lower().strip()) or normalize_col_key(h)
                key_map.append((h, canonical))

            seen_regs: dict[str, int] = {}
            records_to_insert: list[tuple] = []
            issues_to_insert: list[tuple] = []
            total_rows = 0
            valid_rows = 0
            duplicate_rows = 0
            missing_reg_rows = 0

            for r_idx, row in enumerate(rows_iter, start=2):
                if not row or not any(c is not None and str(c).strip() != "" for c in row):
                    continue
                total_rows += 1
                fields_by_key: dict[str, str] = {}
                for i, (orig_h, canon_k) in enumerate(key_map):
                    val = cell_to_str(row[i] if i < len(row) else None)
                    fields_by_key[canon_k] = val
                    # Also keep original header key for renamed-column compatibility
                    if orig_h != canon_k:
                        fields_by_key[orig_h] = val

                reg_no = normalize_reg_no(fields_by_key.get("REGISTER_NUMBER", ""))
                full_name = fields_by_key.get("STUDENT_NAME", "")
                department = fields_by_key.get("DEPARTMENT", "")
                batch = fields_by_key.get("BATCH", "")
                email = fields_by_key.get("STUDENT_EMAIL", "")
                mobile = fields_by_key.get("MOBILE_NUMBER", "")

                if not reg_no:
                    missing_reg_rows += 1
                    issues_to_insert.append((r_idx, "MISSING_REGISTER_NUMBER", "", f"Row {r_idx}: missing register number"))
                    continue

                reg_key = reg_no.casefold()
                is_dup = 0
                if reg_key in seen_regs:
                    duplicate_rows += 1
                    is_dup = 1
                    issues_to_insert.append(
                        (r_idx, "DUPLICATE_REGISTER_NUMBER", reg_no, f"Row {r_idx}: duplicate of row {seen_regs[reg_key]}")
                    )
                else:
                    seen_regs[reg_key] = r_idx
                    valid_rows += 1

                records_to_insert.append(
                    (
                        r_idx,
                        reg_no,
                        reg_key,
                        full_name,
                        normalize_name(full_name),
                        department,
                        department.strip().casefold(),
                        batch,
                        email,
                        mobile,
                        json.dumps(fields_by_key, ensure_ascii=False),
                        is_dup,
                    )
                )
        finally:
            wb.close()

        with self._connect() as conn:
            self._init_schema(conn)
            conn.execute("DELETE FROM student_records;")
            conn.execute("DELETE FROM index_issues;")
            conn.executemany(
                """
                INSERT INTO student_records (
                    row_num, reg_no, reg_no_key, full_name, full_name_norm,
                    department, department_norm, batch, email, mobile, fields_json, is_duplicate
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                records_to_insert,
            )
            if issues_to_insert:
                conn.executemany(
                    "INSERT INTO index_issues (row_num, issue_type, reg_no, detail) VALUES (?, ?, ?, ?)",
                    issues_to_insert,
                )
            meta = {
                "workbook_path": str(self.excel_path),
                "workbook_sha256": sha256,
                "sheet_name": target_sheet,
                "headers": json.dumps(headers, ensure_ascii=False),
                "canonical_keys": json.dumps([k for _, k in key_map], ensure_ascii=False),
                "total_rows": str(total_rows),
                "valid_rows": str(valid_rows),
                "duplicate_rows": str(duplicate_rows),
                "missing_reg_rows": str(missing_reg_rows),
                "indexed_at": datetime.now(timezone.utc).isoformat(),
            }
            conn.executemany(
                "INSERT OR REPLACE INTO index_meta (key, value) VALUES (?, ?)",
                list(meta.items()),
            )
            conn.commit()

        return {
            "workbook_sha256": sha256,
            "sheet_name": target_sheet,
            "headers": headers,
            "total_rows": total_rows,
            "valid_rows": valid_rows,
            "duplicate_rows": duplicate_rows,
            "missing_reg_rows": missing_reg_rows,
        }

    def get_status(self) -> dict[str, Any]:
        if not self.index_db_path.exists():
            return {"indexed": False, "excel_exists": self.excel_path.exists()}
        with self._connect() as conn:
            self._init_schema(conn)
            rows = conn.execute("SELECT key, value FROM index_meta").fetchall()
            meta = {r["key"]: r["value"] for r in rows}
        return {
            "indexed": bool(meta),
            "excel_exists": self.excel_path.exists(),
            "sheet_name": meta.get("sheet_name", ""),
            "total_rows": int(meta.get("total_rows", 0)),
            "valid_rows": int(meta.get("valid_rows", 0)),
            "duplicate_rows": int(meta.get("duplicate_rows", 0)),
            "missing_reg_rows": int(meta.get("missing_reg_rows", 0)),
            "indexed_at": meta.get("indexed_at", ""),
            "workbook_sha256": meta.get("workbook_sha256", ""),
        }

    def _filter_fields(self, raw_fields: dict[str, str], allowed_fields: list[str]) -> dict[str, str]:
        """Strictly enforce per-field access permissions."""
        if not allowed_fields:
            return {}
        out: dict[str, str] = {}
        for req_k in allowed_fields:
            if req_k in raw_fields:
                out[req_k] = raw_fields[req_k]
            else:
                # Case-insensitive fallback for renamed columns
                req_norm = normalize_col_key(req_k)
                if req_norm in raw_fields:
                    out[req_k] = raw_fields[req_norm]
        return out

    def lookup_records(
        self,
        register_numbers: list[str],
        allowed_fields: list[str],
        max_batch_size: int = 500,
    ) -> dict[str, Any]:
        """Look up specific register numbers and return ONLY permitted fields."""
        if len(register_numbers) > max_batch_size:
            raise ValueError(f"Requested {len(register_numbers)} records exceeds max_batch_size ({max_batch_size}).")
        if not self.index_db_path.exists():
            raise RuntimeError("Local Excel index has not been built.")

        cleaned = [normalize_reg_no(r) for r in register_numbers if normalize_reg_no(r)]
        if not cleaned:
            return {"records": {}, "duplicates": [], "missing": []}

        keys = list({r.casefold(): r for r in cleaned}.keys())
        found_map: dict[str, list[sqlite3.Row]] = {}
        with self._connect() as conn:
            # Chunk IN-clause to stay well below SQLite's 999 parameter limit
            for i in range(0, len(keys), 400):
                chunk = keys[i : i + 400]
                placeholders = ",".join("?" for _ in chunk)
                rows = conn.execute(
                    f"SELECT reg_no, reg_no_key, full_name, department, fields_json, is_duplicate "
                    f"FROM student_records WHERE reg_no_key IN ({placeholders})",
                    chunk,
                ).fetchall()
                for row in rows:
                    found_map.setdefault(row["reg_no_key"], []).append(row)

        records_out: dict[str, dict[str, Any]] = {}
        duplicates: list[str] = []
        missing: list[str] = []

        for orig_reg in cleaned:
            rk = orig_reg.casefold()
            matches = found_map.get(rk, [])
            if not matches:
                missing.append(orig_reg)
                continue
            if len(matches) > 1 or any(m["is_duplicate"] for m in matches):
                duplicates.append(orig_reg)
                records_out[orig_reg] = {
                    "status": "DUPLICATE",
                    "register_number": matches[0]["reg_no"],
                    "duplicate_count": len(matches),
                    "fields": {},
                }
                continue
            row = matches[0]
            raw_fields = json.loads(row["fields_json"])
            filtered = self._filter_fields(raw_fields, allowed_fields)
            records_out[orig_reg] = {
                "status": "FOUND",
                "register_number": row["reg_no"],
                "fields": filtered,
            }

        return {"records": records_out, "duplicates": duplicates, "missing": missing}

    def lookup_department(
        self,
        department: str,
        allowed_fields: list[str],
        page: int = 1,
        page_size: int = 100,
        max_batch_size: int = 500,
    ) -> dict[str, Any]:
        """Paginated, bounded lookup for a permitted department."""
        if page_size > max_batch_size or page_size < 1:
            raise ValueError(f"page_size must be between 1 and {max_batch_size}.")
        if not self.index_db_path.exists():
            raise RuntimeError("Local Excel index has not been built.")

        dept_norm = department.strip().casefold()
        offset = (max(1, page) - 1) * page_size
        with self._connect() as conn:
            if dept_norm:
                total = conn.execute(
                    "SELECT COUNT(*) FROM student_records WHERE department_norm = ?",
                    (dept_norm,),
                ).fetchone()[0]
                rows = conn.execute(
                    "SELECT reg_no, fields_json, is_duplicate FROM student_records "
                    "WHERE department_norm = ? ORDER BY row_num LIMIT ? OFFSET ?",
                    (dept_norm, page_size, offset),
                ).fetchall()
            else:
                total = conn.execute("SELECT COUNT(*) FROM student_records").fetchone()[0]
                rows = conn.execute(
                    "SELECT reg_no, fields_json, is_duplicate FROM student_records "
                    "ORDER BY row_num LIMIT ? OFFSET ?",
                    (page_size, offset),
                ).fetchall()

        results = []
        for row in rows:
            if row["is_duplicate"]:
                results.append({"register_number": row["reg_no"], "status": "DUPLICATE", "fields": {}})
            else:
                raw_fields = json.loads(row["fields_json"])
                results.append(
                    {
                        "register_number": row["reg_no"],
                        "status": "FOUND",
                        "fields": self._filter_fields(raw_fields, allowed_fields),
                    }
                )
        return {"total": total, "page": page, "page_size": page_size, "results": results}

    def verify_student_identity(self, register_number: str, full_name: str) -> dict[str, Any]:
        """Restricted lookup for password-free student login (never exposes other records)."""
        reg = normalize_reg_no(register_number)
        name_norm = normalize_name(full_name)
        if not reg or not name_norm or not self.index_db_path.exists():
            return {"matched": False}

        with self._connect() as conn:
            rows = conn.execute(
                "SELECT reg_no, full_name, full_name_norm, department, email, mobile, is_duplicate "
                "FROM student_records WHERE reg_no_key = ?",
                (reg.casefold(),),
            ).fetchall()

        if len(rows) != 1 or rows[0]["is_duplicate"]:
            return {"matched": False}
        row = rows[0]
        if row["full_name_norm"] != name_norm:
            return {"matched": False}

        return {
            "matched": True,
            "register_number": row["reg_no"],
            "full_name": row["full_name"],
            "department": row["department"],
            "email": row["email"],
            "mobile": row["mobile"],
        }
