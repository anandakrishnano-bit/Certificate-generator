import type { PortalKind } from "../App";

export interface PortalNavLink {
  portal: PortalKind;
  label: string;
  href: string;
}

const PORTAL_SUBDOMAIN_PREFIX: Record<PortalKind, string> = {
  STUDENT: "student.",
  FACULTY: "faculty.",
  ADMIN: "admin.",
};

const PORTAL_PATHS: Record<PortalKind, string> = {
  STUDENT: "/student",
  FACULTY: "/faculty",
  ADMIN: "/admin",
};

const PORTAL_LABELS: Record<PortalKind, string> = {
  STUDENT: "Student Portal",
  FACULTY: "Faculty Portal",
  ADMIN: "Administrator Portal",
};

/**
 * Resolve target portal URL for both path-based routing (/student, /faculty, /admin)
 * and portal-specific subdomain hosts (student.*, faculty.*, admin.*).
 */
export function resolvePortalHref(target: PortalKind): string {
  if (typeof window === "undefined") {
    return PORTAL_PATHS[target];
  }
  const host = window.location.hostname.toLowerCase();
  const port = window.location.port ? `:${window.location.port}` : "";
  for (const prefix of Object.values(PORTAL_SUBDOMAIN_PREFIX)) {
    if (host.startsWith(prefix)) {
      const baseHost = host.slice(prefix.length);
      return `${window.location.protocol}//${PORTAL_SUBDOMAIN_PREFIX[target]}${baseHost}${port}`;
    }
  }
  return PORTAL_PATHS[target];
}

/**
 * Cross-portal links permitted from the current portal:
 * - Student Sign-In page ("login"): Faculty Portal only (no Admin Portal link).
 * - Logged-in Student Portal ("portal"): none (no other portal links inside).
 * - Faculty Portal: Student Portal and Administrator Portal (no Faculty self-link).
 * - Administrator Portal: Student Portal and Faculty Portal (no Admin self-link).
 */
export function getCrossPortalLinks(
  currentPortal: PortalKind,
  context: "login" | "portal" = "portal"
): PortalNavLink[] {
  const targets: PortalKind[] =
    currentPortal === "STUDENT"
      ? context === "login"
        ? ["FACULTY"]
        : []
      : currentPortal === "FACULTY"
      ? ["STUDENT", "ADMIN"]
      : ["STUDENT", "FACULTY"];

  return targets.map((portal) => ({
    portal,
    label: PORTAL_LABELS[portal],
    href: resolvePortalHref(portal),
  }));
}
