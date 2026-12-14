/** Typed API client with automatic CSRF cookie handling and session credentials. */

export interface FacultyPermissions {
  can_view_requests: boolean;
  can_approve: boolean;
  can_reject: boolean;
  can_request_info: boolean;
  can_edit_student_info: boolean;
  can_generate_certificates: boolean;
  can_manage_templates: boolean;
  can_manage_questions: boolean;
  can_export_records: boolean;
  allowed_certificate_type_ids: string[];
  allowed_event_ids: string[];
}

export interface PortalUser {
  id: string;
  username: string;
  role: "STUDENT" | "FACULTY" | "ADMIN";
  registration_number: string;
  full_name: string;
  department: string;
  email: string;
  is_active: boolean;
  is_suspended: boolean;
  mfa_enabled: boolean;
  must_change_password: boolean;
  faculty_permissions: FacultyPermissions | null;
}

function getCookie(name: string): string {
  const match = document.cookie.match(new RegExp(`(^| )${name}=([^;]+)`));
  return match ? decodeURIComponent(match[2]) : "";
}

export async function ensureCsrf(): Promise<void> {
  if (!getCookie("csrftoken")) {
    await fetch("/api/auth/csrf/", { credentials: "include" });
  }
}

export async function apiRequest<T = any>(
  url: string,
  options: RequestInit = {}
): Promise<T> {
  const method = (options.method || "GET").toUpperCase();
  if (method !== "GET" && method !== "HEAD") {
    await ensureCsrf();
  }
  const headers: Record<string, string> = {
    ...(options.headers as Record<string, string> | undefined),
  };
  if (!(options.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (method !== "GET" && method !== "HEAD") {
    headers["X-CSRFToken"] = getCookie("csrftoken");
  }

  let resp: Response;
  const controller = new AbortController();
  const extSignal = options.signal;
  let timedOut = false;
  const onExternalAbort = () => controller.abort();
  if (extSignal) {
    if (extSignal.aborted) {
      const abErr: any = new DOMException("Request cancelled", "AbortError");
      abErr.isAborted = true;
      throw abErr;
    }
    extSignal.addEventListener("abort", onExternalAbort, { once: true });
  }
  const timeoutId = window.setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, 30000);
  try {
    resp = await fetch(url, {
      ...options,
      credentials: "include",
      headers,
      signal: controller.signal,
    });
  } catch (err: any) {
    if (err?.name === "AbortError") {
      if (!timedOut && extSignal?.aborted) {
        const abErr: any = new DOMException("Request cancelled", "AbortError");
        abErr.isAborted = true;
        throw abErr;
      }
      throw new Error(
        "Request timed out (408). Outcome unknown — refresh the list to check whether your change was saved before retrying."
      );
    }
    throw new Error(
      "Network connection unavailable. Your request could not reach the server; check Wi-Fi/server status and retry."
    );
  } finally {
    window.clearTimeout(timeoutId);
    if (extSignal) {
      extSignal.removeEventListener("abort", onExternalAbort);
    }
  }

  if (resp.status === 401 && !url.includes("/api/auth/")) {
    window.dispatchEvent(new CustomEvent("unicert:session-expired"));
  }

  if (!resp.ok) {
    const statusDefaults: Record<number, string> = {
      400: "Invalid request (400). Nothing was saved; check highlighted fields and try again.",
      401: "Authentication required (401). Please sign in again.",
      403: "Permission denied (403). Your account is not authorized for this action.",
      404: "Requested resource was not found (404).",
      408: "Request timeout (408). Outcome unknown — refresh before retrying.",
      409: "Conflicting or duplicate operation (409). No partial changes were saved; refresh to view current state.",
      413: "Uploaded file is too large (413). Maximum permitted upload size is 15 MB.",
      422: "Submitted data failed validation (422). Nothing was saved.",
      429: "Too many requests (429). Please wait a moment and try again.",
      500: "Internal server error (500). Outcome unknown — refresh to verify state before retrying.",
      502: "Backend application unavailable (502). Your change was not processed; retry shortly.",
      503: "Service temporarily unavailable (503). Retry shortly.",
      504: "Server gateway timeout (504). Outcome unknown — refresh before retrying to avoid duplicates.",
    };
    let detail = statusDefaults[resp.status] || `Request failed (${resp.status})`;
    try {
      const err = await resp.json();
      if (err?.detail) {
        detail = err.detail;
        if (err.next_step) detail = `${detail} ${err.next_step}`;
      }
      if (err?.correlation_id) detail = `${detail} (Ref: ${err.correlation_id})`;
    } catch {
      // Non-JSON response (e.g., Nginx 502/503/413); keep status-mapped user message
    }
    throw new Error(detail);
  }
  return resp.json();
}
