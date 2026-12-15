import React, { useEffect, useState } from "react";
import { getEnvironmentContext, PortalUser, subscribeEnvironmentContext } from "../api/client";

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
  lastSyncedAt?: string;
  children: React.ReactNode;
}

export const PortalShell: React.FC<PortalShellProps> = ({
  user,
  navItems,
  activeKey,
  onSelectNav,
  onLogout,
  unreadNotifications = 0,
  lastSyncedAt,
  children,
}) => {
  const [collapsed, setCollapsed] = useState(() => window.innerWidth < 992);
  const [isMobile, setIsMobile] = useState(() => window.innerWidth < 992);
  const [envCtx, setEnvCtx] = useState(() => getEnvironmentContext());

  useEffect(() => subscribeEnvironmentContext(setEnvCtx), []);

  useEffect(() => {
    const onResize = () => {
      const mobile = window.innerWidth < 992;
      setIsMobile(mobile);
      setCollapsed(mobile);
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
      <header className="ucert-topbar">
        <div className={`ucert-brand ${!isMobile && collapsed ? "collapsed" : ""}`}>
          <span className="ucert-brand-emblem">UC</span>
          {(isMobile || !collapsed) && <span>U-CERT</span>}
        </div>
        <div className="ucert-topbar-main">
          <button
            type="button"
            className="ucert-collapse-btn"
            onClick={() => setCollapsed((c) => !c)}
            aria-label="Toggle navigation"
            aria-expanded={!collapsed}
          >
            ≡
          </button>

          <div className="ucert-user-menu">
            {envCtx.isStaging && (
              <span className="ucert-staging-pill d-none d-md-inline-block" title="Temporary staging and testing server (synthetic data only)">
                {envCtx.label}
              </span>
            )}
            {lastSyncedAt && (
              <span className="d-none d-md-inline small text-white-50" title="Last server sync">
                Synced {lastSyncedAt}
              </span>
            )}
            {unreadNotifications > 0 && (
              <span className="badge bg-warning text-dark rounded-0">
                {unreadNotifications} Notice{unreadNotifications > 1 ? "s" : ""}
              </span>
            )}
            <span className="ucert-user-badge">
              <span className="ucert-user-avatar">
                {(user.full_name || user.username || "U").slice(0, 1).toUpperCase()}
              </span>
              <span className="ucert-user-name-text">{userDisplay}</span>
            </span>
            <button
              type="button"
              className="btn btn-sm btn-outline-light ucert-btn"
              onClick={onLogout}
            >
              Sign Out
            </button>
          </div>
        </div>
      </header>

      <div className="ucert-layout">
        {isMobile && !collapsed && (
          <div className="ucert-mobile-backdrop" onClick={() => setCollapsed(true)} aria-hidden="true" />
        )}
        <aside className={`ucert-sidebar ${collapsed ? "collapsed" : ""}`}>
          {(isMobile || !collapsed) && (
            <div className="ucert-nav-section">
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
              className={`ucert-nav-item ${activeKey === item.key ? "active" : ""}`}
              onClick={() => {
                onSelectNav(item.key);
                if (isMobile) setCollapsed(true);
              }}
              title={item.label}
            >
              <span style={{ width: 16, textAlign: "center", opacity: 0.85 }}>
                {item.icon}
              </span>
              {(isMobile || !collapsed) && <span>{item.label}</span>}
            </button>
          ))}
        </aside>

        <main className="ucert-content">
          {envCtx.isStaging && (
            <div className="ucert-staging-banner mb-3" role="note">
              <strong>{envCtx.label}:</strong> Temporary testing server using synthetic data only. Not authoritative institutional production records.
            </div>
          )}
          {children}
        </main>
      </div>
    </div>
  );
};
