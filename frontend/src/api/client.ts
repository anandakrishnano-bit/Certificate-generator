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

export interface CmsRequestOptions extends RequestInit {
  silentBackground?: boolean;
  timeoutMs?: number;
}

export type PortalKind = "STUDENT" | "FACULTY" | "ADMIN";

/**
 * Determine which portal ('STUDENT', 'FACULTY', 'ADMIN') the active browser tab is serving.
 * Sent via X-CMS-Portal header and _portal query parameter on downloads so each portal
 * maintains an isolated session cookie even when hosted on a single origin (e.g. Quick Tunnel).
 */
export function detectCurrentPortal(): PortalKind {
  if (typeof window === "undefined") return "STUDENT";
  const host = window.location.hostname.toLowerCase();
  if (host.startsWith("admin.")) return "ADMIN";
  if (host.startsWith("faculty.")) return "FACULTY";
  if (host.startsWith("student.")) return "STUDENT";

  const path = window.location.pathname.toLowerCase();
  if (path.startsWith("/admin")) return "ADMIN";
  if (path.startsWith("/faculty")) return "FACULTY";
  if (path.startsWith("/student")) return "STUDENT";

  const param = new URLSearchParams(window.location.search).get("portal")?.toUpperCase();
  if (param === "ADMIN" || param === "FACULTY" || param === "STUDENT") return param;

  return "STUDENT";
}

export function withPortalParam(url: string): string {
  const portal = detectCurrentPortal();
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}_portal=${encodeURIComponent(portal)}`;
}

const TRANSIENT_RETRY_DELAY_MS = 350;
const HEALTH_PROBE_TIMEOUT_MS = 4500;
let inFlightHealthCheck: Promise<boolean> | null = null;
let inFlightSessionCheck: Promise<boolean | null> | null = null;
let consecutiveBackgroundOfflineFailures = 0;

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

function markServerOnline(): void {
  consecutiveBackgroundOfflineFailures = 0;
  emitServerOnline();
}

function isGatewayHttpStatus(status: number): boolean {
  return status === 502 || status === 503 || status === 504;
}

async function waitWithAbort(ms: number, signal?: AbortSignal | null): Promise<void> {
  if (signal?.aborted) {
    const abErr: any = new DOMException("Request cancelled", "AbortError");
    abErr.isAborted = true;
    throw abErr;
  }
  await new Promise<void>((resolve, reject) => {
    const id = window.setTimeout(() => {
      if (signal) signal.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      window.clearTimeout(id);
      const abErr: any = new DOMException("Request cancelled", "AbortError");
      abErr.isAborted = true;
      reject(abErr);
    };
    if (signal) signal.addEventListener("abort", onAbort, { once: true });
  });
}

/**
 * Single-flight health verification so transient single-packet drops do not trigger
 * a full-screen offline takeover while the backend is still serving /api/health/.
 */
export function confirmServerReachable(): Promise<boolean> {
  if (inFlightHealthCheck) return inFlightHealthCheck;
  inFlightHealthCheck = (async () => {
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => ctrl.abort(), HEALTH_PROBE_TIMEOUT_MS);
    try {
      const resp = await fetch("/api/health/", {
        method: "GET",
        credentials: "include",
        cache: "no-store",
        headers: { "X-CMS-Portal": detectCurrentPortal() },
        signal: ctrl.signal,
      });
      if (resp.status === 502 || resp.status === 504) {
        return false;
      }
      if (resp.status === 503) {
        try {
          const data = await resp.json();
          if (data?.db_ok === true) {
            markServerOnline();
            return true;
          }
        } catch {
          // gateway error payload
        }
        return false;
      }
      markServerOnline();
      return true;
    } catch {
      return false;
    } finally {
      window.clearTimeout(timer);
      inFlightHealthCheck = null;
    }
  })();
  return inFlightHealthCheck;
}

async function maybeEmitServerOffline(
  detail: Omit<ServerOfflineDetail, "checkedAt">,
  silentBackground = false
): Promise<boolean> {
  const reachable = await confirmServerReachable();
  if (reachable) {
    return true;
  }
  if (silentBackground) {
    consecutiveBackgroundOfflineFailures += 1;
    if (consecutiveBackgroundOfflineFailures < 2) {
      return false;
    }
  }
  emitServerOffline(detail);
  return false;
}

/**
 * Confirm with /api/auth/me/ before kicking a user back to Login so credential-modal
 * errors (401) or transient network hiccups never log out a live session.
 * Returns true if confirmed unauthenticated, false if still logged in or server unreachable.
 */
async function confirmSessionUnauthenticated(): Promise<boolean> {
  if (!inFlightSessionCheck) {
    inFlightSessionCheck = (async () => {
      try {
        const resp = await fetch("/api/auth/me/", {
          method: "GET",
          credentials: "include",
          cache: "no-store",
          headers: { "X-CMS-Portal": detectCurrentPortal() },
        });
        if (resp.status === 200) return false;
        if (resp.status === 401 || resp.status === 403) return true;
        return null;
      } catch {
        return null;
      } finally {
        inFlightSessionCheck = null;
      }
    })();
  }
  const result = await inFlightSessionCheck;
  return result === true;
}

function getCookie(name: string): string {
  const match = document.cookie.match(new RegExp(`(^| )${name}=([^;]+)`));
  return match ? decodeURIComponent(match[2]) : "";
}

async function fetchFreshCsrfCookie(silentBackground = false): Promise<void> {
  for (let attempt = 1; attempt <= 2; attempt++) {
    let csrfResp: Response;
    try {
      csrfResp = await fetch("/api/auth/csrf/", {
        credentials: "include",
        cache: "no-store",
        headers: { "X-CMS-Portal": detectCurrentPortal() },
      });
    } catch {
      if (attempt < 2) {
        await waitWithAbort(TRANSIENT_RETRY_DELAY_MS);
        continue;
      }
      const msg = "CMS server is unreachable or offline. Check your connection and retry.";
      const reachable = await maybeEmitServerOffline(
        { message: msg, status: 0, url: "/api/auth/csrf/" },
        silentBackground
      );
      throw new Error(
        reachable
          ? "Temporary connection interruption while preparing request. Please retry."
          : msg
      );
    }
    if (isGatewayHttpStatus(csrfResp.status)) {
      if (attempt < 2) {
        await waitWithAbort(TRANSIENT_RETRY_DELAY_MS);
        continue;
      }
      const msg = `CMS application server is offline or unavailable (HTTP ${csrfResp.status}).`;
      const reachable = await maybeEmitServerOffline(
        { message: msg, status: csrfResp.status, url: "/api/auth/csrf/" },
        silentBackground
      );
      throw new Error(
        reachable
          ? "Temporary server gateway interruption. Please retry."
          : msg
      );
    }
    markServerOnline();
    return;
  }
}

export async function ensureCsrf(silentBackground = false): Promise<void> {
  if (!getCookie("csrftoken")) {
    await fetchFreshCsrfCookie(silentBackground);
  }
}

export async function forceRefreshCsrf(silentBackground = false): Promise<void> {
  await fetchFreshCsrfCookie(silentBackground);
}

export async function apiRequest<T = any>(
  url: string,
  options: CmsRequestOptions = {}
): Promise<T> {
  const { silentBackground = false, timeoutMs = 30000, ...fetchOptions } = options;
  const method = (fetchOptions.method || "GET").toUpperCase();
  const isSafeMethod = method === "GET" || method === "HEAD";
  if (!isSafeMethod) {
    await ensureCsrf(silentBackground);
  }
  const headers: Record<string, string> = {
    ...(fetchOptions.headers as Record<string, string> | undefined),
    "X-CMS-Portal": detectCurrentPortal(),
  };
  if (!(fetchOptions.body instanceof FormData) && !headers["Content-Type"]) {
    headers["Content-Type"] = "application/json";
  }
  if (!isSafeMethod) {
    headers["X-CSRFToken"] = getCookie("csrftoken");
  }

  const extSignal = fetchOptions.signal;
  const canRetry = isSafeMethod;
  const maxAttempts = canRetry ? 2 : 1;
  let csrfRetried = false;

  for (let attempt = 1; ; attempt++) {
    let resp: Response;
    const controller = new AbortController();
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
    }, timeoutMs);

    try {
      resp = await fetch(url, {
        ...fetchOptions,
        credentials: "include",
        headers,
        signal: controller.signal,
      });
    } catch (err: any) {
      window.clearTimeout(timeoutId);
      if (extSignal) {
        extSignal.removeEventListener("abort", onExternalAbort);
      }
      if (err?.name === "AbortError" && !timedOut && extSignal?.aborted) {
        const abErr: any = new DOMException("Request cancelled", "AbortError");
        abErr.isAborted = true;
        throw abErr;
      }
      if (attempt < maxAttempts) {
        await waitWithAbort(TRANSIENT_RETRY_DELAY_MS, extSignal);
        continue;
      }
      if (err?.name === "AbortError") {
        const timeoutMsg =
          "The CMS server took too long to respond or appears offline (408).";
        const reachable = await maybeEmitServerOffline(
          { message: timeoutMsg, status: 408, url },
          silentBackground
        );
        throw new Error(
          reachable
            ? "Request timed out due to a temporary connection delay. Please try again."
            : timeoutMsg
        );
      }
      const offlineMsg =
        "Network connection unavailable. The CMS server is offline or unreachable right now.";
      const reachable = await maybeEmitServerOffline(
        { message: offlineMsg, status: 0, url },
        silentBackground
      );
      throw new Error(
        reachable
          ? "Temporary network hiccup while contacting the server. Please try again."
          : offlineMsg
      );
    } finally {
      window.clearTimeout(timeoutId);
      if (extSignal) {
        extSignal.removeEventListener("abort", onExternalAbort);
      }
    }

    // Auto-recover once if CSRF token cookie rotated across tabs or went stale
    if (!isSafeMethod && resp.status === 403 && !csrfRetried) {
      const clonedText = await resp.clone().text().catch(() => "");
      if (/csrf/i.test(clonedText)) {
        csrfRetried = true;
        await forceRefreshCsrf(silentBackground);
        headers["X-CSRFToken"] = getCookie("csrftoken");
        attempt -= 1;
        continue;
      }
    }

    const isCredentialOrAuthEndpoint =
      url.startsWith("/api/auth/login/") ||
      url.startsWith("/api/auth/student/") ||
      url.startsWith("/api/auth/forgot-password/") ||
      url.startsWith("/api/auth/reset-password/") ||
      url.startsWith("/api/auth/reauthenticate/") ||
      url.startsWith("/api/auth/change-password/") ||
      url.startsWith("/api/auth/mfa/") ||
      url.startsWith("/api/auth/me/") ||
      url.startsWith("/api/auth/logout/");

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

      const looksUnauthenticated =
        resp.status === 401 ||
        (resp.status === 403 &&
          (errBody?.code === "not_authenticated" ||
            /authentication credentials/i.test(String(errBody?.detail || detail))));
      if (looksUnauthenticated && !isCredentialOrAuthEndpoint) {
        if (await confirmSessionUnauthenticated()) {
          window.dispatchEvent(new CustomEvent("cms:session-expired"));
        }
      }

      const isGatewayOffline =
        resp.status === 502 ||
        resp.status === 504 ||
        (resp.status === 503 && (!errBody || errBody?.code === "service_unavailable" || errBody?.status === "unhealthy"));

      if (isGatewayOffline && attempt < maxAttempts) {
        await waitWithAbort(TRANSIENT_RETRY_DELAY_MS, extSignal);
        continue;
      }

      if (isGatewayOffline) {
        await maybeEmitServerOffline({ message: detail, status: resp.status, url }, silentBackground);
      } else {
        markServerOnline();
      }
      const errObj: any = new Error(detail);
      errObj.status = resp.status;
      errObj.data = errBody;
      throw errObj;
    }

    markServerOnline();
    if (resp.status === 204) {
      return {} as T;
    }
    const text = await resp.text();
    return (text ? JSON.parse(text) : {}) as T;
  }

  throw new Error("Unable to complete request.");
}

export async function promptAndReauthenticate(
  actionLabel: string,
  requireMfa = true
): Promise<boolean> {
  return requestMaskedReauth(actionLabel, requireMfa);
}
