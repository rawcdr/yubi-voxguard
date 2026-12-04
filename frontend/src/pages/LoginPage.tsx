import { useState, type FormEvent } from "react";
import { voxguardApi } from "../api/client";
import type { DashboardAuthSessionResponse } from "../types/api";

export function LoginPage({ onSuccess }: { onSuccess: (sess: DashboardAuthSessionResponse) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setError(null);
    try {
      const sess = await voxguardApi.login(username, password);
      setPassword("");
      onSuccess(sess);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="login-shell">
      <section className="card login-card">
        <div className="brand-lockup" style={{ marginBottom: 16 }}>
          <span className="brand-mark" aria-hidden="true">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor">
              <path d="M12 3a9 9 0 1 0 0 18V3Z" />
            </svg>
          </span>
          <div>
            <div className="brand-title" style={{ fontSize: 22 }}>
              VoxGuard
            </div>
            <div className="brand-subtitle">AI Voice Safety &amp; Audit Console</div>
          </div>
        </div>

        <h1 style={{ marginTop: 0, marginBottom: 8, fontFamily: "var(--font-serif)", fontSize: 28, fontWeight: 400 }}>
          VoxGuard Operator Sign In
        </h1>
        <p style={{ color: "var(--text-secondary)", fontSize: 13, marginTop: 0, marginBottom: 16 }}>
          Authentication sets a short-lived HttpOnly session cookie. Credentials are verified
          server-side and never stored in browser storage.
        </p>

        {error ? (
          <div className="alert-banner alert-error" role="alert" style={{ marginBottom: 14 }}>
            <span>{error}</span>
          </div>
        ) : null}

        <form onSubmit={(e) => void handleSubmit(e)} style={{ display: "flex", flexDirection: "column", gap: 14 }}>
          <div className="field">
            <label htmlFor="login-username">Operator Username</label>
            <input
              id="login-username"
              type="text"
              autoComplete="username"
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>
          <div className="field">
            <label htmlFor="login-password">Password</label>
            <input
              id="login-password"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>
          <button
            type="submit"
            className="btn btn-primary"
            style={{ width: "100%", height: 40, justifyContent: "center" }}
            disabled={submitting}
          >
            {submitting ? "Signing in..." : "Sign In"}
          </button>
        </form>
      </section>
    </div>
  );
}
