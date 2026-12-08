import React, { useEffect, useState } from "react";
import { apiRequest, PortalUser } from "./api/client";
import { AdminPortal } from "./pages/AdminPortal";
import { FacultyPortal } from "./pages/FacultyPortal";
import { LoginPage } from "./pages/LoginPage";
import { StudentPortal } from "./pages/StudentPortal";

export const App: React.FC = () => {
  const [user, setUser] = useState<PortalUser | null>(null);
  const [checking, setChecking] = useState(true);

  useEffect(() => {
    apiRequest<{ user: PortalUser }>("/api/auth/me/")
      .then((res) => setUser(res.user))
      .catch(() => setUser(null))
      .finally(() => setChecking(false));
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
    return <div className="p-4 text-center text-muted">Loading SIS-KARE Portal...</div>;
  }

  if (!user) {
    return <LoginPage onLoginSuccess={setUser} />;
  }

  if (user.role === "STUDENT") {
    return <StudentPortal user={user} onLogout={handleLogout} />;
  }
  if (user.role === "FACULTY") {
    return <FacultyPortal user={user} onLogout={handleLogout} />;
  }
  return <AdminPortal user={user} onLogout={handleLogout} />;
};

export default App;
