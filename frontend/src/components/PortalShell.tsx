import React, { useEffect, useState } from "react";
import { PortalUser } from "../api/client";

export interface NavItem {
  key: string;
  label: string;
  icon: string;
}

interface PortalShellProps {
  user: PortalUser;
  navItems: NavItem[];
  activeKey: string;
  onSelectNav: (key: string) => void;
  onLogout: () => void;
  unreadNotifications?: number;
  children: React.ReactNode;
}

export const PortalShell: React.FC<PortalShellProps> = ({
  user,
  navItems,
  activeKey,
  onSelectNav,
  onLogout,
  unreadNotifications = 0,
  children,
}) => {
  const [collapsed, setCollapsed] = useState(() => window.innerWidth < 768);

  useEffect(() => {
    const onResize = () => {
      if (window.innerWidth < 768) {
        setCollapsed(true);
      }
    };
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  const userDisplay =
    user.role === "STUDENT" && user.registration_number
      ? user.registration_number
      : `${user.full_name || user.username} (${user.role})`;

  return (
    <div>
      <header className="sis-topbar">
        <div className={`sis-brand ${collapsed ? "collapsed" : ""}`}>
          <span className="sis-brand-emblem">UC</span>
          {!collapsed && <span>U-CERT</span>}
        </div>
        <div className="sis-topbar-main">
          <button
            type="button"
            className="sis-collapse-btn"
            onClick={() => setCollapsed((c) => !c)}
            aria-label="Toggle navigation"
          >
            ≡
          </button>

          <div className="sis-user-menu">
            {unreadNotifications > 0 && (
              <span className="badge bg-warning text-dark rounded-0">
                {unreadNotifications} Notice{unreadNotifications > 1 ? "s" : ""}
              </span>
            )}
            <span className="sis-user-badge">
              <span className="sis-user-avatar">
                {(user.full_name || user.username || "U").slice(0, 1).toUpperCase()}
              </span>
              <span>{userDisplay}</span>
            </span>
            <button
              type="button"
              className="btn btn-sm btn-outline-light sis-btn"
              onClick={onLogout}
            >
              Sign Out
            </button>
          </div>
        </div>
      </header>

      <div className="sis-layout">
        <aside className={`sis-sidebar ${collapsed ? "collapsed" : ""}`}>
          {!collapsed && (
            <div className="sis-nav-section">
              {user.role === "STUDENT"
                ? "U-CERT Student Portal"
                : user.role === "FACULTY"
                ? "U-CERT Faculty Portal"
                : "U-CERT Administrator Portal"}
            </div>
          )}
          {navItems.map((item) => (
            <button
              key={item.key}
              type="button"
              className={`sis-nav-item ${activeKey === item.key ? "active" : ""}`}
              onClick={() => onSelectNav(item.key)}
              title={item.label}
            >
              <span style={{ width: 16, textAlign: "center", opacity: 0.85 }}>
                {item.icon}
              </span>
              {!collapsed && <span>{item.label}</span>}
            </button>
          ))}
        </aside>

        <main className="sis-content">{children}</main>
      </div>
    </div>
  );
};
