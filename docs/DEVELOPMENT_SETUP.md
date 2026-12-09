# U-CERT Local Development Setup

## Prerequisites
- Python 3.12+
- Node.js 20+ and npm
- Git

## 1. Clone & Python Backend Setup (Windows PowerShell)
```powershell
git clone https://github.com/anandakrishnano-bit/Certificate-generator.git UniCertPortal
cd UniCertPortal
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
```
*(Linux/macOS: `python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt`)*

## 2. Database & Bootstrap Accounts
```powershell
cd backend
..\.venv\Scripts\python.exe manage.py migrate
```
Create a development administrator using `bootstrap_admin`:
```powershell
$env:INITIAL_ADMIN_USERNAME="dev_admin"
$env:INITIAL_ADMIN_PASSWORD="ChangeMeStrong123!"
..\.venv\Scripts\python.exe manage.py bootstrap_admin
```
*(In `config.settings.development`, local SQLite `backend/db.sqlite3` and ephemeral dev keys in `backend/.local_runtime/` are auto-configured.)*

## 3. Start Backend & Frontend
Terminal 1 (Backend on port `8000`):
```powershell
cd backend
..\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```
Terminal 2 (Frontend on port `5173`, proxying `/api` to `127.0.0.1:8000`):
```powershell
cd frontend
npm install
npm run dev -- --port 5173
```

## 4. Access the Three Portals Locally
- **Student Portal:** `http://localhost:5173/student` (or `http://student.localhost:5173`)
- **Faculty Portal:** `http://localhost:5173/faculty` (or `http://faculty.localhost:5173`)
- **Administrator Portal:** `http://localhost:5173/admin` (or `http://admin.localhost:5173`)
