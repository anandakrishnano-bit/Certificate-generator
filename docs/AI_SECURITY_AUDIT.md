# CMS AI Security Audit Determination

**System:** Certificate Management System (CMS / `UniCertPortal`)  
**Audit Baseline Referenced:** OWASP Top 10 for LLM Applications, NIST AI Risk Management Framework (AI RMF 1.0)  
**Audit Scope:** Full local repository inspection (`backend/`, `frontend/`, `local_connector/`, `deploy/`, `.venv/`, `node_modules/`)  
**Determination:** **NOT APPLICABLE (`N/A`) — Zero AI, LLM, or ML Inference Functionality Present**

---

## 1. Executive Determination

CMS does **not** implement, call, host, embed, fine-tune, or integrate any Large Language Model (LLM), Generative AI API, external AI endpoint, vector database, autonomous agent loop, RAG pipeline, or predictive machine-learning model in application code.

Accordingly:
- **OWASP Top 10 for LLM Applications (LLM01–LLM10):** `Not Applicable` (no prompts, LLM outputs, system prompts, plugins, embeddings, or model-driven execution exist).
- **NIST AI RMF (Govern, Map, Measure, Manage):** `Not Applicable` to current CMS workflows; no probabilistic decisioning is performed on student records, certificate approvals, or eligibility verification.

All certificate eligibility evaluation, master-Excel comparison (`verification_engine.py`), PDF bounding-box fitting (`pdf_service.py`), RBAC authorization, and audit logging are strictly deterministic.

---

## 2. Repository & Dependency Verification Evidence

1. **Manifest & Lockfile Inspection:**
   - [backend/requirements.txt](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements.txt) and the hash-verified lockfile [backend/requirements.lock](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements.lock) (34 pinned packages) contain only Django 5.2 LTS / DRF 3.18, `cryptography`, `argon2-cffi`, `PyOTP`, `openpyxl`, `msoffcrypto-tool`, `PyMuPDF 1.28.2`, `pikepdf`, `fonttools`, `psycopg[binary]`, `whitenoise`, `gunicorn`, and `boto3`.
   - [frontend/package.json](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/frontend/package.json) declares only `react`, `react-dom`, `bootstrap`, and build-time TypeScript/Vite tooling.
2. **Source Pattern Scan:**
   - Searching across `backend/`, `frontend/src/`, and `local_connector/` confirmed **zero** imports or usages of `openai`, `anthropic`, `google.generativeai`, `langchain`, `llama_index`, `transformers`, `torch`, `tensorflow`, `onnxruntime`, `pymupdf4llm`, or `pymupdf_layout`, and zero external AI HTTP endpoints.
3. **Remediated `PyMuPDF` Transitive Footprint:**
   - Earlier inspection of `.venv` flagged `PyMuPDF 2.2` pulling `onnxruntime 1.32.0`, `pymupdf4llm`, `pymupdf_layout`, `numpy`, `networkx`, `protobuf`, `flatbuffers`, `PyYAML`, and `tabulate`.
   - **Remediated:** [backend/requirements.txt](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements.txt) now constrains `PyMuPDF<2.0,>=1.24.0` (`pymupdf 1.28.2` installed, with an empty `Requires` list), and all 9 unused RAG/ML/ONNX transitive packages were removed from `.venv` and excluded from `backend/requirements.lock`.

---

## 3. Future Governance Trigger

Even though no AI/ML runtime or `onnxruntime` package exists in CMS today:
- Should the institution later propose AI/LLM features (such as automated document OCR, AI eligibility summaries, or chatbot support), a dedicated AI RMF + OWASP LLM Top 10 threat model (covering student PII data-residency under DPDP Act 2023, prompt injection via uploaded PDFs/answers, and human-in-the-loop approval guarantees) must be completed prior to implementation.
