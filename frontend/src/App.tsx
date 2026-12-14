import React, { Suspense, useEffect, useState } from "react";
import { apiRequest, PortalUser } from "./api/client";
import { UcertSkeletonTable, UcertTopProgress } from "./components/UcertLoader";
import { LoginPage } from "./pages/LoginPage";

// Code-split each portal so student/faculty browsers never download admin bundles
const StudentPortal = React.lazy(() =>
  import("./pages/StudentPortal").then((m) => ({ default: m.StudentPortal }))
);
const FacultyPortal = React.lazy(() =>
  import("./pages/FacultyPortal").then((m) => ({ default: m.FacultyPortal }))
);
const AdminPortal = React.lazy(() =>
  import("./pages/AdminPortal").then((m) => ({ default: m.AdminPortal }))
);

export type PortalKind = "STUDENT" | "FACULTY" | "ADMIN";

function detectPortalFromLocation(): PortalKind {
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

export const App: React.FC = () => {
  const [user, setUser] = useState<PortalUser | null>(null);
  const [checking, setChecking] = useState(true);
  const [activePortal, setActivePortal] = useState<PortalKind>(() => detectPortalFromLocation());
  const [portalLinks, setPortalLinks] = useState<{ student: string; faculty: string; admin: string } | undefined>();

  useEffect(() => {
    const label = activePortal === "STUDENT" ? "Student Portal" : activePortal === "FACULTY" ? "Faculty Portal" : "Administrator Portal";
    document.title = `U-CERT | ${label}`;
  }, [activePortal]);

  useEffect(() => {
    Promise.all([
      apiRequest<{ portal: PortalKind | null; portals: { student: string; faculty: string; admin: string } }>(
        "/api/portal/context/"
      ).catch(() => null),
      apiRequest<{ user: PortalUser }>("/api/auth/me/").catch(() => null),
    ])
      .then(([ctx, me]) => {
        if (ctx?.portal) setActivePortal(ctx.portal);
        if (ctx?.portals) setPortalLinks(ctx.portals);
        setUser(me?.user ?? null);
      })
      .finally(() => setChecking(false));

    const onExpired = () => setUser(null);
    window.addEventListener("unicert:session-expired", onExpired);
    return () => window.removeEventListener("unicert:session-expired", onExpired);
  }, []);

  const handleLogout = async () => {
    try {
      await apiRequest("/api/auth/logout/", { method: "POST" });
    } catch {
      // ignore
    }
    setUser(null);
  };

  if (checking) {
    return (
      <div className="ucert-login-wrapper">
        <UcertTopProgress active={true} />
        <div className="ucert-login-box p-3">
          <div className="mb-2 fw-semibold">Loading U-CERT...</div>
          <UcertSkeletonTable rows={3} cols={2} />
        </div>
      </div>
    );
  }

  if (!user) {
    return (
      <LoginPage
        activePortal={activePortal}
        portalLinks={portalLinks}
        onLoginSuccess={setUser}
      />
    );
  }

  // Strict client-side guard matching backend host/role isolation
  if (user.role !== activePortal) {
    return (
      <div className="ucert-login-wrapper">
        <header className="ucert-topbar">
          <div className="ucert-brand">
            <span className="ucert-brand-emblem">UC</span>
            <span>U-CERT</span>
          </div>
          <div className="ucert-topbar-main">
            <span>U-CERT — University Certificate Management System</span>
          </div>
        </header>
        <div className="ucert-login-box p-3">
          <div className="alert alert-danger rounded-0 mb-3">
            <strong>Access Denied:</strong> Your account ({user.role}) is not authorized for the{" "}
            {activePortal} Portal.
          </div>
          <button type="button" className="btn ucert-btn ucert-btn-primary w-100" onClick={handleLogout}>
            Sign Out & Return to Portal Login
          </button>
        </div>
      </div>
    );
  }

  const fallback = (
    <div className="ucert-login-wrapper">
      <UcertTopProgress active={true} />
      <div className="ucert-login-box p-3">
        <UcertSkeletonTable rows={4} cols={3} />
      </div>
    </div>
  );

  return (
    <Suspense fallback={fallback}>
      {activePortal === "STUDENT" && <StudentPortal user={user} onLogout={handleLogout} />}
      {activePortal === "FACULTY" && <FacultyPortal user={user} onLogout={handleLogout} />}
      {activePortal === "ADMIN" && <AdminPortal user={user} onLogout={handleLogout} />}
    </Suspense>
  );
};

export default App;
