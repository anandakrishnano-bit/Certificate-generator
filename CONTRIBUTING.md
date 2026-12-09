# Contributing to U-CERT

Thank you for contributing to **U-CERT — University Certificate Management System**.

## Development Workflow
1. Create a feature branch from `main` (e.g., `git checkout -b feat/your-change`).
2. Follow [DEVELOPMENT_SETUP.md](docs/DEVELOPMENT_SETUP.md) to run the Django backend and React/Vite frontend locally.
3. Keep security boundaries intact:
   - Never expose the master Excel workbook to student or faculty browsers.
   - Enforce all role and permission checks in Django views/permissions, never only in the React UI.
   - Never commit `.env`, private keys, SQLite databases, or real student records.
4. Run all checks before opening a pull request:
   - Backend: `.\.venv\Scripts\python.exe -m pytest -v` (inside `backend/`)
   - Frontend: `npm run build` (inside `frontend/`)
5. Open a pull request using `.github/PULL_REQUEST_TEMPLATE.md`.

For full architectural context, read [MAINTAINERS_GUIDE.md](MAINTAINERS_GUIDE.md).
