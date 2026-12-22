"""Secure Local Data Connector HTTP/HTTPS server for Administrator's computer.

Security controls:
- TLS support (HTTPS via --cert and --key)
- HMAC-SHA256 device authentication (X-Device-Id, X-Timestamp, X-Nonce, X-Signature)
- Request expiration (60s window)
- Replay attack protection (seen-nonce TTL cache)
- Per-device rate limiting
- Strict request scope validation (no full-workbook download, no arbitrary queries)
- Local JSONL audit logging (never logs secrets or passwords)
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from local_connector.index_engine import LocalExcelIndex


class ConnectorSecurityState:
    """In-memory replay cache, rate limiter, and audit logger for the local connector."""

    def __init__(
        self,
        device_id: str,
        shared_secret: str,
        max_batch_size: int = 500,
        rate_limit_per_min: int = 120,
        audit_log_path: str | Path | None = None,
    ):
        self.device_id = device_id
        self.shared_secret = shared_secret.encode("utf-8")
        self.max_batch_size = max_batch_size
        self.rate_limit_per_min = rate_limit_per_min
        self.audit_log_path = Path(audit_log_path) if audit_log_path else Path("connector_audit.jsonl")
        self._lock = threading.Lock()
        self._nonces: dict[str, float] = {}
        self._rate_hits: list[float] = []

    def verify_request(
        self,
        method: str,
        path: str,
        body_bytes: bytes,
        headers: Any,
    ) -> tuple[bool, int, str]:
        dev_id = str(headers.get("X-Device-Id", "")).strip()
        ts_raw = str(headers.get("X-Timestamp", "")).strip()
        nonce = str(headers.get("X-Nonce", "")).strip()
        sig = str(headers.get("X-Signature", "")).strip()

        if not dev_id or not ts_raw or not nonce or not sig:
            return False, 401, "Missing connector authentication headers."
        if not hmac.compare_digest(dev_id, self.device_id):
            return False, 403, "Unknown or unauthorized connector device."

        try:
            ts = float(ts_raw)
        except ValueError:
            return False, 400, "Invalid timestamp."

        now = time.time()
        if abs(now - ts) > 60.0:
            return False, 401, "Request expired."

        # Verify HMAC signature BEFORE mutating replay-nonce or rate-limit state to prevent unauthenticated DoS
        body_hash = hashlib.sha256(body_bytes).hexdigest()
        canonical = f"{method.upper()}:{path}:{ts_raw}:{nonce}:{body_hash}".encode("utf-8")
        expected_sig = hmac.new(self.shared_secret, canonical, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig.lower(), expected_sig.lower()):
            return False, 401, "Invalid HMAC signature."

        with self._lock:
            # Prune expired nonces (> 120s) and rate hits (> 60s)
            cutoff_nonce = now - 120.0
            self._nonces = {k: v for k, v in self._nonces.items() if v >= cutoff_nonce}
            if nonce in self._nonces:
                return False, 409, "Replay detected (duplicate nonce)."
            self._nonces[nonce] = now

            cutoff_rate = now - 60.0
            self._rate_hits = [t for t in self._rate_hits if t >= cutoff_rate]
            if len(self._rate_hits) >= self.rate_limit_per_min:
                return False, 429, "Connector rate limit exceeded."
            self._rate_hits.append(now)

        return True, 200, "OK"

    def log_event(self, action: str, details: dict[str, Any], success: bool = True) -> None:
        entry = {
            "timestamp": time.time(),
            "device_id": self.device_id,
            "action": action,
            "success": success,
            "details": details,
        }
        with self._lock:
            with self.audit_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def make_connector_handler(index: LocalExcelIndex, security: ConnectorSecurityState):
    """Create a request handler bound to the local index and security state."""

    class ConnectorHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return  # Suppress default stderr logging

        def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status_code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _handle(self, method: str) -> None:
            try:
                length = int(self.headers.get("Content-Length", "0") or 0)
            except ValueError:
                self._send_json(400, {"detail": "Invalid Content-Length header."})
                return
            if length < 0:
                self._send_json(400, {"detail": "Invalid Content-Length header."})
                return
            if length > 2 * 1024 * 1024:
                self._send_json(413, {"detail": "Payload too large."})
                return
            body_bytes = self.rfile.read(length) if length > 0 else b""
            ok, code, msg = security.verify_request(method, self.path, body_bytes, self.headers)
            if not ok:
                security.log_event("auth_rejected", {"path": self.path, "reason": msg}, success=False)
                self._send_json(code, {"detail": msg})
                return

            try:
                data = json.loads(body_bytes.decode("utf-8")) if body_bytes else {}
            except json.JSONDecodeError:
                self._send_json(400, {"detail": "Invalid JSON body."})
                return

            if method == "GET" and self.path == "/health":
                st = index.get_status()
                security.log_event("health_check", {"indexed": st.get("indexed", False)})
                self._send_json(200, {"status": "CONNECTED", "index": st})
                return

            if method == "POST" and self.path == "/v1/lookup":
                reg_numbers = data.get("register_numbers") or []
                allowed_fields = data.get("allowed_fields") or []
                if not isinstance(reg_numbers, list) or not isinstance(allowed_fields, list):
                    self._send_json(400, {"detail": "register_numbers and allowed_fields must be lists."})
                    return
                if len(reg_numbers) > security.max_batch_size:
                    security.log_event(
                        "scope_rejected",
                        {"requested_count": len(reg_numbers), "max_batch_size": security.max_batch_size},
                        success=False,
                    )
                    self._send_json(400, {"detail": f"Batch exceeds max_batch_size ({security.max_batch_size})."})
                    return
                result = index.lookup_records(
                    register_numbers=[str(x) for x in reg_numbers],
                    allowed_fields=[str(x) for x in allowed_fields],
                    max_batch_size=security.max_batch_size,
                )
                security.log_event(
                    "records_lookup",
                    {
                        "requested_count": len(reg_numbers),
                        "found_count": len(result["records"]),
                        "missing_count": len(result["missing"]),
                        "fields": allowed_fields,
                    },
                )
                self._send_json(200, result)
                return

            if method == "POST" and self.path == "/v1/lookup-department":
                dept = str(data.get("department", "")).strip()
                allowed_fields = data.get("allowed_fields") or []
                try:
                    page = max(1, int(data.get("page", 1)))
                    page_size = int(data.get("page_size", 100))
                except (TypeError, ValueError):
                    self._send_json(400, {"detail": "Invalid pagination parameters."})
                    return
                if not dept:
                    self._send_json(400, {"detail": "Department is required."})
                    return
                if page_size > security.max_batch_size or page_size < 1:
                    self._send_json(400, {"detail": f"page_size must be between 1 and {security.max_batch_size}."})
                    return
                result = index.lookup_department(
                    department=dept,
                    allowed_fields=[str(x) for x in allowed_fields],
                    page=page,
                    page_size=page_size,
                    max_batch_size=security.max_batch_size,
                )
                security.log_event(
                    "department_lookup",
                    {"department": dept, "page": page, "page_size": page_size, "fields": allowed_fields},
                )
                self._send_json(200, result)
                return

            if method == "POST" and self.path == "/v1/verify-student":
                reg = str(data.get("register_number", ""))
                full_name = str(data.get("full_name", ""))
                result = index.verify_student_identity(reg, full_name)
                security.log_event("student_identity_check", {"matched": result.get("matched", False)})
                self._send_json(200, result)
                return

            self._send_json(404, {"detail": "Endpoint not found."})

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

    return ConnectorHandler


def run_connector_server(
    excel_path: str,
    device_id: str,
    shared_secret: str,
    host: str = "127.0.0.1",
    port: int = 8765,
    sheet_name: str | None = None,
    max_batch_size: int = 500,
    certfile: str | None = None,
    keyfile: str | None = None,
) -> None:
    index = LocalExcelIndex(excel_path)
    summary = index.rebuild_index(sheet_name=sheet_name)
    print(f"[CMS Local Connector] Indexed {summary['valid_rows']} rows from {excel_path}")

    security = ConnectorSecurityState(
        device_id=device_id,
        shared_secret=shared_secret,
        max_batch_size=max_batch_size,
    )
    server = ThreadingHTTPServer((host, port), make_connector_handler(index, security))
    if certfile and keyfile:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(certfile=certfile, keyfile=keyfile)
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
        print(f"[CMS Local Connector] Listening with TLS on https://{host}:{port}")
    else:
        print(f"[CMS Local Connector] Listening locally on http://{host}:{port}")
    server.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="CMS Secure Local Excel Connector")
    parser.add_argument("--excel", required=True, help="Path to local master Excel workbook")
    parser.add_argument("--device-id", required=True, help="Registered ConnectorDevice ID")
    parser.add_argument("--secret", required=True, help="ConnectorDevice shared secret")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--sheet", default=None)
    parser.add_argument("--max-batch-size", type=int, default=500)
    parser.add_argument("--cert", default=None, help="TLS certificate PEM path")
    parser.add_argument("--key", default=None, help="TLS private key PEM path")
    args = parser.parse_args()
    run_connector_server(
        excel_path=args.excel,
        device_id=args.device_id,
        shared_secret=args.secret,
        host=args.host,
        port=args.port,
        sheet_name=args.sheet,
        max_batch_size=args.max_batch_size,
        certfile=args.cert,
        keyfile=args.key,
    )
