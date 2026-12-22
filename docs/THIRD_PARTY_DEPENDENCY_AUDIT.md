# CMS Third-Party Dependency & Supply-Chain Audit

**Audit Date:** 2026-12-22  
**Python Environment Audited:** `UniCertPortal\.venv` (`Python 3.12.10` / Windows host)  
**Frontend Environment Audited:** `UniCertPortal\frontend\node_modules` (`npm` / Vite 5.4.21)

---

## 1. Python Backend Dependencies (`backend/requirements.lock` & Manifests)

During remediation:
- Test-only dependencies (`reportlab`, `pytest`, `pytest-django`, `pip-audit`) reside exclusively in [backend/requirements-dev.txt](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements-dev.txt).
- **Django upgraded to `5.2.20` (`LTS`)** (`Django>=5.2,<5.3`), extending upstream Django security maintenance through April 2028.
- **`djangorestframework` upgraded to `3.18.3`** (`>=3.18.2`), resolving 3 advisories reported by `pip-audit` (`CVE-2026-114136`, `CVE-2026-114137`, `CVE-2026-114138`).
- **`pip` upgraded in `.venv` from `25.0.1` to `26.3.1`**, resolving 6 `PYSEC-2026-*` `pip` installer advisories.
- **`PyMuPDF` constrained to `<2.0,>=1.24.0` (`pymupdf 1.28.2` installed)**, cleanly removing `pymupdf4llm`, `pymupdf_layout`, `onnxruntime 1.32.0`, `numpy 2.5.5`, `networkx 3.7`, `protobuf 7.36.2`, `flatbuffers 25.12.19`, `PyYAML 6.0.4`, and `tabulate 0.10.0` from `.venv` and runtime dependencies.
- **Deterministic Lockfile Generated:** [backend/requirements.lock](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements.lock) pins all **34 runtime packages** with PyPI SHA-256 hashes (verified `pip install --dry-run --no-deps --require-hashes -r backend/requirements.lock` exit code `0`).

### Runtime Direct Dependencies ([backend/requirements.txt](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements.txt))

| Package | Specifier | Pinned Lock Version | Verified License (`importlib.metadata`) | Security / Functional Role & Observations |
| --- | --- | --- | --- | --- |
| `Django` | `>=5.2,<5.3` | `5.2.20` | `BSD-3-Clause` | Core web framework, ORM, CSRF, session auth (`LTS`). |
| `djangorestframework` | `>=3.18.2` | `3.18.3` | `BSD-3-Clause` | REST API views, session auth, exception handler (`CVE-2026-114136..114138` fixed). |
| `django-cors-headers` | `>=4.4.0` | `4.9.0` | `MIT` | Cross-origin header enforcement & optional Quick Tunnel origin regex. |
| `argon2-cffi` | `>=23.1.0` | `25.1.0` | `MIT` | Argon2id password & backup-code hashing (`Argon2PasswordHasher`). |
| `cryptography` | `>=43.0.0` | `51.0.1` | `Apache-2.0 OR BSD-3-Clause` | AES-256-GCM envelope encryption (`crypto_utils.py`). |
| `PyOTP` | `>=2.9.0` | `2.12.4` | `MIT` | RFC 6238 TOTP MFA verification with monotonic `last_totp_step` replay protection. |
| `openpyxl` | `>=3.1.2` | `3.1.5` | `MIT` | Master Excel parsing (`read_only=True, data_only=True`) and export generation with formula-neutralization and ZIP-bomb checks. |
| `msoffcrypto-tool` | `>=5.4.0` | `6.1.0` | `MIT` | Decrypts password-protected `.xlsx` workbooks strictly in RAM (`io.BytesIO`). |
| `PyMuPDF` (`pymupdf`) | `<2.0,>=1.24.0` | `1.28.2` | **`Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License`** | `Requires: ` empty (zero ONNX/AI bloat). **OPEN INSTITUTIONAL LICENSING DECISION:** AGPL-3.0 copyleft applies to network-delivered portals unless the university purchases a commercial Artifex license or commissions an engineering migration to a permissive library (`pypdfium2` + `pypdf`, requiring replacement of `get_text("rawdict")`/`apply_redactions`/`TextWriter`). |
| `pikepdf` | `>=9.0.0` | `10.18.4` | `MPL-2.0` | PDF structural preservation & rendering support (pulls transitive `lxml 6.2.1`, `packaging 26.4`, `pillow 13.0.0`). |
| `fonttools` | `>=4.53.0` | `4.69.1` | `MIT` | Font glyph metrics calculation for non-overflow certificate fitting. |
| `psycopg[binary]` | `>=3.2.0` | `3.3.10` | `LGPL-3.0-only` | PostgreSQL 16 DB driver. |
| `whitenoise` | `>=6.7.0` | `6.12.0` | `MIT` | Static asset serving fallback for Gunicorn. |
| `gunicorn` | `>=23.0.0` | `27.0.1` | `MIT` | Production WSGI server bound strictly to `127.0.0.1:8000`. |
| `boto3` | `>=1.35.0` | `1.44.20` | `Apache-2.0` | Optional S3/R2 private object storage & backup replication (`botocore 1.44.20`, `urllib3 2.8.0`). |

### Development & Audit Tools ([backend/requirements-dev.txt](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements-dev.txt))

| Package | Specifier | Installed Version | License | Notes |
| --- | --- | --- | --- | --- |
| `reportlab` | `>=4.2.0` | `5.1.3` | `BSD` | PDF test fixture generation (`tests/test_pdf_fitting_and_preview.py`). |
| `pytest` | `>=8.3.0` | `9.2.0` | `MIT` | Backend test runner (`tests/`). |
| `pytest-django` | `>=4.9.0` | `4.14.0` | `BSD-3-Clause` | Django test suite integration. |
| `pip-audit` | `>=2.8.0` | Installed in `.venv` | `Apache-2.0` | Live OSV/PyPI CVE vulnerability scanner (`backend/requirements.lock`). |

---

## 2. Live Vulnerability Scan Findings (`pip-audit` & `npm audit`)

### Transitive Advisory Note: `pillow 13.0.0` (`CVE-2026-137940`)
- **Affected Package:** `pillow==13.0.0` (pulled transitively by `pikepdf 10.18.4`; not imported directly by CMS).
- **Advisory:** `CVE-2026-137940` (`ImageMath` `DIV_I` and `MOD_I` operations on TIFF `mode="I"` integer images). Upstream fix `13.1.0` was not yet published to PyPI at scan time (latest PyPI release observed: `13.0.0`).
- **Exposure in CMS:** Zero direct call path (`PIL`/`ImageMath` is never imported by CMS, and uploads reject TIFF files at both magic-byte validation and extension filtering, accepting only `%PDF-`, PNG, and JPEG).
- **Remediation Trigger:** Upgrade `pillow` inside [backend/requirements.lock](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements.lock) via `--upgrade-package pillow` and drop `--ignore-vuln CVE-2026-137940` in [ci_deploy.yml](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/.github/workflows/ci_deploy.yml) as soon as PyPI publishes `pillow>=13.1.0`.

### Verified Scan Outputs (Post-Final Code Edits)
```text
pip_audit -r backend/requirements.lock --disable-pip --ignore-vuln CVE-2026-137940 --progress-spinner=off
-> No known vulnerabilities found, 1 ignored (exit code 0)

npm audit --omit=dev
-> found 0 vulnerabilities (exit code 0)

pip check
-> No broken requirements found. (exit code 0)
```

---

## 3. JavaScript Frontend Dependencies (`frontend/package.json`)

| Package | `package.json` Range | Installed Runtime Version | Security Notes |
| --- | --- | --- | --- |
| `react` | `^18.3.1` | `18.3.1` | Production UI framework; zero `dangerouslySetInnerHTML` usage. |
| `react-dom` | `^18.3.1` | `18.3.1` | DOM rendering. |
| `bootstrap` | `^5.3.3` | `5.3.9` | Bundled locally (`dist/assets/`) rather than via external CDN. |

---

## 4. Supply-Chain Findings Status

1. **`VULN-DEP-01` (Lockfile & Deterministic Install):** **Locally Verified** — 34-package SHA-256 [backend/requirements.lock](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements.lock) enforced across [setup_home_server.sh](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/setup_home_server.sh), [ucert-ctl.sh](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/ucert-ctl.sh), and [ci_deploy.yml](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/.github/workflows/ci_deploy.yml).
2. **`VULN-DEP-02` (`PyMuPDF` Footprints & License):** **Bloat Fixed Locally (`PyMuPDF 1.28.2`, `onnxruntime` removed) / AGPL-3.0 Licensing Remains an Institutional Decision** — Artifex commercial license procurement vs replacing `PyMuPDF` with permissive PDF tooling.
3. **`VULN-DEP-03` (Django LTS Lifecycle):** **Locally Verified** — Upgraded to `Django 5.2.20 LTS`.
4. **`VULN-DEP-04` (Vulnerability Scanning & CI Gates):** **Locally Verified / One Upstream Transitive CVE Tracked** — `drf 3.18.3` & `pip 26.3.1` upgraded, `pip-audit` + `npm audit` integrated into CI, residual `pillow 13.0.0` `CVE-2026-137940` mitigated & explicitly monitored pending `13.1.0` PyPI release.
