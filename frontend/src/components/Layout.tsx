import { useState, type ReactNode } from "react";
import { NavLink } from "react-router-dom";
import type { DashboardAuthSessionResponse } from "../types/api";

interface LayoutProps {
  title: string;
  children: ReactNode;
  pollingMs: number | null;
  onPollingChange: (ms: number | null) => void;
  lastRefreshedAt: Date | null;
  refreshing: boolean;
  onManualRefresh: () => void;
  session: DashboardAuthSessionResponse | null;
  onLogout: () => void;
}

const NAV_ITEMS = [
  { to: "/", label: "Overview" },
  { to: "/jobs", label: "Evaluation Jobs" },
  { to: "/violations", label: "Violations & Findings" },
  { to: "/infrastructure", label: "Workers & Infra" },
  { to: "/policies", label: "Policies" },
];

export function Layout({
  title,
  children,
  pollingMs,
  onPollingChange,
  lastRefreshedAt,
  refreshing,
  onManualRefresh,
  session,
  onLogout,
}: LayoutProps) {
  const [navOpen, setNavOpen] = useState(false);

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>

      <aside className={`sidebar ${navOpen ? "open" : ""}`} aria-label="Primary Navigation">
        <div className="sidebar-brand">
          <p className="brand-title">VoxGuard Operations</p>
          <p className="brand-subtitle">Voice AI Safety &amp; Audit Console</p>
        </div>

        <nav className="sidebar-nav">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              onClick={() => setNavOpen(false)}
            >
              {item.label}
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div>
            Auth:{" "}
            <strong>
              {session?.auth_required ? `${session.username ?? "operator"} (session)` : "local-demo"}
            </strong>
          </div>
          {session?.auth_required && session.authenticated ? (
            <button
              type="button"
              className="btn"
              style={{ marginTop: 8, width: "100%", justifyContent: "center" }}
              onClick={onLogout}
            >
              Sign out
            </button>
          ) : null}
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="mobile-menu-btn"
              aria-label="Toggle navigation menu"
              onClick={() => setNavOpen((prev) => !prev)}
            >
              Menu
            </button>
            <h1 className="topbar-title">{title}</h1>
          </div>

          <div className="topbar-controls">
            <span className="refresh-meta" aria-live="polite">
              {refreshing
                ? "Refreshing..."
                : lastRefreshedAt
                  ? `Updated ${lastRefreshedAt.toISOString().slice(11, 19)}Z`
                  : "Not yet updated"}
            </span>
            <label htmlFor="poll-interval" className="refresh-meta">
              Auto-refresh:
            </label>
            <select
              id="poll-interval"
              value={pollingMs === null ? "off" : String(pollingMs)}
              onChange={(e) => {
                const v = e.target.value;
                onPollingChange(v === "off" ? null : Number(v));
              }}
            >
              <option value="15000">15s</option>
              <option value="30000">30s</option>
              <option value="60000">60s</option>
              <option value="off">Paused</option>
            </select>
            <button type="button" className="btn" onClick={onManualRefresh} disabled={refreshing}>
              Refresh
            </button>
          </div>
        </header>

        <main id="main-content" className="content" tabIndex={-1}>
          {children}
        </main>
      </div>
    </div>
  );
}
