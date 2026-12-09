# U-CERT System Architecture

U-CERT (**University Certificate Management System**) uses a **shared central Django 5 + DRF backend** serving **three role-isolated React portals** (`StudentPortal`, `FacultyPortal`, `AdminPortal`), paired with an optional **Administrator-local Excel Data Connector** (`local_connector/`).

## High-Level Architecture

```mermaid
flowchart LR
    subgraph Browsers["User Browsers (Code-Split React SPAs)"]
        S["Student Portal<br/>student.u-cert.* or /student"]
        F["Faculty Portal<br/>faculty.u-cert.* or /faculty"]
        A["Administrator Portal<br/>admin.u-cert.* or /admin"]
    end

    subgraph Cloud["Cloud Application (Django 5 + DRF + Gunicorn)"]
        MW["SecurityHeadersAndSessionMiddleware<br/>Host + Role Isolation, CSP, Revocation"]
        API["REST APIs<br/>accounts / certificates / masterdata / audit"]
        PDF["PDF Engine<br/>PyMuPDF + ReportLab + pikepdf"]
        DB[("PostgreSQL / SQLite<br/>Operational DB")]
        S3[("Private Object Storage<br/>S3 / R2 or Local Private Dir")]
    end

    subgraph AdminPC["Administrator Workstation (Private)"]
        XLS[("Master Excel Workbook<br/>.xlsx / .xlsm")]
        IDX[("Local SQLite Index<br/>.unicert_index.sqlite3")]
        CON["local_connector.server<br/>HMAC-SHA256 + Nonce + TLS"]
    end

    S -->|HTTPS + Host-only Cookie| MW
    F -->|HTTPS + Host-only Cookie| MW
    A -->|HTTPS + Host-only Cookie + MFA| MW
    MW --> API
    API --> DB
    API --> PDF
    PDF --> S3
    API -->|"Scoped Lookup (HMAC + Nonce + 60s TTL)"| CON
    CON --> IDX
    IDX -.->|"Read-only Rebuild"| XLS
```

## Portal Isolation Design
1. **Frontend Code-Splitting:** `frontend/src/App.tsx` lazy-loads `StudentPortal`, `FacultyPortal`, and `AdminPortal` via `React.lazy()`. Students and faculty never download the administrator bundle.
2. **Host-Only Cookies:** `SESSION_COOKIE_DOMAIN = None` and `CSRF_COOKIE_DOMAIN = None` prevent session cookies from being shared across `student.*`, `faculty.*`, and `admin.*` subdomains.
3. **Middleware + View RBAC:** `SecurityHeadersAndSessionMiddleware` validates `resolve_portal_from_request(request)` against `user.role` and blocks cross-portal API prefixes (`/api/faculty/*`, `/api/admin/*`), while every view also enforces `IsStudentRole`, `IsFacultyOrAdmin`, or `IsAdminRole`.
