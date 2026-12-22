/** Typed API client with automatic CSRF cookie handling and session credentials. */
import { requestMaskedReauth } from "../components/ReauthModal";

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
  mfa_mandatory?: boolean;
  mfa_enrollment_required?: boolean;
  mfa_backup_codes_remaining?: number;
  must_change_password: boolean;
  faculty_permissions: FacultyPermissions | null;
}

export interface PrivacyNoticeConfig {
  text: string;
  url: string;
  officer_name: string;
  officer_contact: string;
  minor_note: string;
}

export interface EnvironmentContext {
  label: string;
  isStaging: boolean;
  privacyNotice?: PrivacyNoticeConfig | null;
}

let currentEnvContext: EnvironmentContext = { label: "PRODUCTION", isStaging: false, privacyNotice: null };
const envListeners = new Set<(ctx: EnvironmentContext) => void>();

export function getEnvironmentContext(): EnvironmentContext {
  return currentEnvContext;
}

export function setEnvironmentContext(next: EnvironmentContext): void {
  currentEnvContext = next;
  envListeners.forEach((fn) => fn(next));
}

export function subscribeEnvironmentContext(fn: (ctx: EnvironmentContext) => void): () => void {
  envListeners.add(fn);
  fn(currentEnvContext);
  return () => {
    envListeners.delete(fn);
  };
}

export interface ServerOfflineDetail {
  message: string;
  status?: number;
  url?: string;
  checkedAt: string;
}

function emitServerOffline(detail: Omit<ServerOfflineDetail, "checkedAt">): void {
  window.dispatchEvent(
    new CustomEvent<ServerOfflineDetail>("cms:server-offline", {
      detail: { ...detail, checkedAt: new Date().toLocaleTimeString() },
    })
  );
}

function emitServerOnline(): void {
  window.dispatchEvent(new CustomEvent("cms:server-online"));
}

function getCookie(name: string): string {
  const match = document.cookie.match(new RegExp(`(^| )${name}=([^;]+)`));
  return match ? decodeURIComponent(match[2]) : "";
}

export async function ensureCsrf(): Promise<void> {
  if (!getCookie("csrftoken")) {
    let csrfResp: Response;
    try {
      csrfResp = await fetch("/api/auth/csrf/", { credentials: "include" });
    } catch {
      const msg = "CMS server is unreachable or offline. Check your connection and retry.";
      emitServerOffline({ message: msg, status: 0, url: "/api/auth/csrf/" });
      throw new Error(msg);
    }
    if (csrfResp.status === 502 || csrfResp.status === 503 || csrfResp.status === 504) {
      const msg = `CMS application server is offline or unavailable (HTTP ${csrfResp.status}).`;
      emitServerOffline({ message: msg, status: csrfResp.status, url: "/api/auth/csrf/" });
      throw new Error(msg);
    }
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
      const timeoutMsg =
        "The CMS server took too long to respond or appears offline (408).";
      emitServerOffline({ message: timeoutMsg, status: 408, url });
      throw new Error(timeoutMsg);
    }
    const offlineMsg =
      "Network connection unavailable. The CMS server is offline or unreachable right now.";
    emitServerOffline({ message: offlineMsg, status: 0, url });
    throw new Error(offlineMsg);
  } finally {
    window.clearTimeout(timeoutId);
    if (extSignal) {
      extSignal.removeEventListener("abort", onExternalAbort);
    }
  }

  const isUnauthAuthEndpoint =
    url.startsWith("/api/auth/login/") ||
    url.startsWith("/api/auth/student/initiate/") ||
    url.startsWith("/api/auth/forgot-password/") ||
    url.startsWith("/api/auth/reset-password/");
  if (resp.status === 401 && !isUnauthAuthEndpoint) {
    window.dispatchEvent(new CustomEvent("cms:session-expired"));
  }

  if (!resp.ok) {
      const statusDefaults: Record<number, string> = {
      400: "Invalid input. Please check the entered details and try again.",
      401: "Authentication required. Please sign in again.",
      403: "Access is not permitted for this action.",
      404: "Requested resource was not found.",
      408: "Request timed out. Refresh before retrying.",
      409: "Conflicting or duplicate operation. Refresh to view current state.",
      413: "Uploaded file is too large. Maximum permitted upload size is 15 MB.",
      422: "Submitted data could not be validated. Nothing was saved.",
      429: "Too many requests. Please wait a moment and try again.",
      500: "Unable to complete request right now. Please try again shortly.",
      502: "Service temporarily unavailable. Please retry shortly.",
      503: "Service temporarily unavailable. Retry shortly.",
      504: "Service response timed out. Refresh before retrying.",
    };
    const internalLeakPattern =
      /(traceback\s*\(|file\s+"|sqlstate|psycopg|operationalerror|integrityerror|attributeerror|typeerror|keyerror|runtimeerror|secret_key|master_key|fernet|otpauth:\/\/|\/opt\/|\/var\/lib\/|[a-z]:\\|postgresql:\/\/|sqlite:\/\/|-----begin )/i;
    let detail = statusDefaults[resp.status] || "Request could not be completed.";
    let errBody: any = null;
    try {
      errBody = await resp.json();
      if (resp.status < 500 && errBody && typeof errBody === "object") {
        let candidate = "";
        if (typeof errBody.detail === "string") {
          candidate = errBody.detail.trim();
        } else {
          for (const val of Object.values(errBody)) {
            if (typeof val === "string" && val.trim()) {
              candidate = val.trim();
              break;
            }
            if (Array.isArray(val) && typeof val[0] === "string" && val[0].trim()) {
              candidate = val[0].trim();
              break;
            }
          }
        }
        if (candidate && !internalLeakPattern.test(candidate)) {
          detail = candidate;
        }
      }
    } catch {
      // Non-JSON response (e.g., Nginx 502/503/413); keep sanitized status message
    }
    const isGatewayOffline =
      resp.status === 502 ||
      resp.status === 504 ||
      (resp.status === 503 && (!errBody || errBody?.code === "service_unavailable" || errBody?.status === "unhealthy"));
    if (isGatewayOffline) {
      emitServerOffline({ message: detail, status: resp.status, url });
    } else {
      emitServerOnline();
    }
    const errObj: any = new Error(detail);
    errObj.status = resp.status;
    errObj.data = errBody;
    throw errObj;
  }
  emitServerOnline();
  if (resp.status === 204) {
    return {} as T;
  }
  const text = await resp.text();
  return (text ? JSON.parse(text) : {}) as T;
}

export async function promptAndReauthenticate(
  actionLabel: string,
  requireMfa = true
): Promise<boolean> {
  return requestMaskedReauth(actionLabel, requireMfa);
}
