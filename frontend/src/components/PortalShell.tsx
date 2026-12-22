import React, { useEffect, useState } from "react";
import { getEnvironmentContext, PortalUser, subscribeEnvironmentContext } from "../api/client";
import type { PortalKind } from "../App";
import { getCrossPortalLinks } from "../utils/portalLinks";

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

  const currentRole: PortalKind =
    user.role === "ADMIN" || user.role === "FACULTY" ? user.role : "STUDENT";
  const crossPortalLinks = getCrossPortalLinks(currentRole, "portal");

  return (
    <div>
      <header className="cms-topbar">
        <div className={`cms-brand ${!isMobile && collapsed ? "collapsed" : ""}`}>
          <span className="cms-brand-crest">
            <img
              src="/branding/college-crest.png"
              alt="Institution Crest"
              className="cms-brand-crest-img"
            />
          </span>
          {(isMobile || !collapsed) && <span>CMS</span>}
        </div>
        <div className="cms-topbar-main">
          <button
            type="button"
            className="cms-collapse-btn"
            onClick={() => setCollapsed((c) => !c)}
            aria-label="Toggle navigation"
            aria-expanded={!collapsed}
          >
            ≡
          </button>

          <div className="cms-user-menu">
            {envCtx.isStaging && (
              <span className="cms-staging-pill d-none d-md-inline-block" title="Temporary staging and testing server (synthetic data only)">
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
            <span className="cms-user-badge">
              <span className="cms-user-avatar">
                {(user.full_name || user.username || "U").slice(0, 1).toUpperCase()}
              </span>
              <span className="cms-user-name-text">{userDisplay}</span>
            </span>
            <button
              type="button"
              className="btn btn-sm btn-outline-light cms-btn"
              onClick={onLogout}
            >
              Sign Out
            </button>
          </div>
        </div>
      </header>

      <div className="cms-layout">
        {isMobile && !collapsed && (
          <div className="cms-mobile-backdrop" onClick={() => setCollapsed(true)} aria-hidden="true" />
        )}
        <aside className={`cms-sidebar ${collapsed ? "collapsed" : ""}`}>
          {(isMobile || !collapsed) && (
            <div className="cms-nav-section">
              {user.role === "STUDENT"
                ? "CMS Student Portal"
                : user.role === "FACULTY"
                ? "CMS Faculty Portal"
                : "CMS Administrator Portal"}
            </div>
          )}
          {navItems.map((item) => (
            <button
              key={item.key}
              type="button"
              className={`cms-nav-item ${activeKey === item.key ? "active" : ""}`}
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

          {crossPortalLinks.length > 0 && (
            <>
              <div className="cms-sidebar-divider" />
              {(isMobile || !collapsed) && (
                <div className="cms-nav-section">Other Portals</div>
              )}
              {crossPortalLinks.map((link) => (
                <a
                  key={link.portal}
                  href={link.href}
                  className="cms-nav-item text-decoration-none"
                  title={`Switch to ${link.label} (signs out current session)`}
                  onClick={async (e) => {
                    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                    e.preventDefault();
                    await Promise.resolve(onLogout());
                    window.location.assign(link.href);
                  }}
                >
                  <span style={{ width: 16, textAlign: "center", opacity: 0.85 }}>⇄</span>
                  {(isMobile || !collapsed) && <span>{link.label}</span>}
                </a>
              ))}
            </>
          )}
        </aside>

        <main className="cms-content">
          {envCtx.isStaging && (
            <div className="cms-staging-banner mb-3" role="note">
              <strong>{envCtx.label}:</strong> Temporary testing server using synthetic data only. Not authoritative institutional production records.
            </div>
          )}
          {children}
        </main>
      </div>
    </div>
  );
};
