import { useState, type FormEvent, type ReactNode } from "react";
import { NavLink, useNavigate } from "react-router-dom";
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

interface NavItem {
  to: string;
  label: string;
  icon: ReactNode;
}

const NAV_ITEMS: NavItem[] = [
  {
    to: "/",
    label: "Overview",
    icon: (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
        <rect x="3" y="3" width="7" height="9" rx="2" />
        <rect x="14" y="3" width="7" height="5" rx="2" />
        <rect x="14" y="12" width="7" height="9" rx="2" />
        <rect x="3" y="16" width="7" height="5" rx="2" />
      </svg>
    ),
  },
  {
    to: "/jobs",
    label: "Evaluation Jobs",
    icon: (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
        <path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2" />
        <rect x="9" y="3" width="6" height="4" rx="1.5" />
        <path d="M9 12h6M9 16h4" />
      </svg>
    ),
  },
  {
    to: "/violations",
    label: "Violations & Findings",
    icon: (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
        <path d="M12 3 3 19h18L12 3Z" />
        <path d="M12 9v4M12 16h.01" />
      </svg>
    ),
  },
  {
    to: "/infrastructure",
    label: "Workers & Infra",
    icon: (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
        <rect x="3" y="4" width="18" height="6" rx="2" />
        <rect x="3" y="14" width="18" height="6" rx="2" />
        <path d="M7 7h.01M7 17h.01" />
      </svg>
    ),
  },
  {
    to: "/policies",
    label: "Policies",
    icon: (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
        <path d="M12 3 5 6v6c0 4.5 3 7.7 7 9 4-1.3 7-4.5 7-9V6l-7-3Z" />
        <path d="m9.5 12 1.8 1.8 3.4-3.6" />
      </svg>
    ),
  },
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
  const [quickQuery, setQuickQuery] = useState("");
  const navigate = useNavigate();

  const handleQuickJump = (e: FormEvent) => {
    e.preventDefault();
    const q = quickQuery.trim().toLowerCase();
    if (!q) {
      return;
    }
    if (q.includes("viol") || q.includes("otp") || q.includes("crit") || q.includes("high")) {
      void navigate("/violations");
    } else if (q.includes("work") || q.includes("redis") || q.includes("infra")) {
      void navigate("/infrastructure");
    } else if (q.includes("pol")) {
      void navigate("/policies");
    } else {
      void navigate("/jobs");
    }
    setNavOpen(false);
  };

  const displayName = session?.auth_required ? (session.username ?? "operator") : "local-demo";
  const initials = displayName.slice(0, 2).toUpperCase();

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-content">
        Skip to main content
      </a>

      <aside className={`sidebar ${navOpen ? "open" : ""}`} aria-label="Primary Navigation">
        <div className="sidebar-brand">
          <div className="brand-lockup">
            <span className="brand-mark" aria-hidden="true">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
                <path d="M12 3a9 9 0 1 0 0 18V3Z" />
              </svg>
            </span>
            <div>
              <p className="brand-title">VoxGuard</p>
              <p className="brand-subtitle">Safety &amp; Audit Console</p>
            </div>
          </div>

          <button
            type="button"
            className="icon-pill-btn"
            aria-label="Quick refresh telemetry"
            onClick={onManualRefresh}
            title="Refresh telemetry"
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
              <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9" />
              <path d="M13.73 21a2 2 0 0 1-3.46 0" />
            </svg>
          </button>
        </div>

        <form className="sidebar-search" onSubmit={handleQuickJump}>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <circle cx="11" cy="11" r="7" />
            <path d="m20 20-3.5-3.5" />
          </svg>
          <input
            type="text"
            aria-label="Quick jump search"
            placeholder="Jump: jobs, violations..."
            value={quickQuery}
            onChange={(e) => setQuickQuery(e.target.value)}
          />
        </form>

        <nav className="sidebar-nav">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.to === "/"}
              className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              onClick={() => setNavOpen(false)}
            >
              {item.icon}
              <span>{item.label}</span>
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="operator-pill">
            <span className="operator-avatar" aria-hidden="true">
              {initials}
            </span>
            <div>
              <div style={{ fontWeight: 600, color: "var(--text-primary)" }}>
                {session?.auth_required ? `${displayName} (session)` : "local-demo"}
              </div>
              <div className="refresh-meta">VoxGuard Operations</div>
            </div>
          </div>

          {session?.auth_required && session.authenticated ? (
            <button
              type="button"
              className="btn"
              style={{ width: "100%", justifyContent: "center" }}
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
