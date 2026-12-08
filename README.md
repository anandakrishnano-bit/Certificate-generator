# University Certificate Management Portal (SIS-KARE)

Role-based institutional web portal for **Students**, **Faculty**, and **Administrators**, featuring encrypted master Excel integration, dynamic custom field discovery, conditional application workflows, and genuine PDF certificate generation.

## Structure

- `backend/` — Django 5 + Django REST Framework + PyMuPDF + pikepdf + ReportLab + openpyxl + Argon2id + AES-256-GCM
- `frontend/` — React + TypeScript + Bootstrap 5 (SIS-KARE institutional theme)
- `docs/` — Threat Model (OWASP ASVS 5.0), Deployment & Backup/Recovery Procedures

## Local Development

```powershell
# 1. Backend
.\.venv\Scripts\python.exe backend\manage.py migrate
.\.venv\Scripts\python.exe backend\manage.py runserver 8000

# 2. Frontend
cd frontend
npm install
npm run dev
```
