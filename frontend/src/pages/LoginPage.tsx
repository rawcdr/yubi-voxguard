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
    <div
      style={{
        minHeight: "100vh",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: 20,
      }}
    >
      <section className="card" style={{ maxWidth: 400, width: "100%" }}>
        <h1 style={{ marginTop: 0, fontSize: 18 }}>VoxGuard Operator Sign In</h1>
        <p style={{ color: "var(--text-secondary)", fontSize: 13 }}>
          Authentication sets a short-lived HttpOnly session cookie. Credentials are verified
          server-side and never stored in browser storage.
        </p>

        {error ? (
          <div className="alert-banner alert-error" role="alert" style={{ marginBottom: 12 }}>
            <span>{error}</span>
          </div>
        ) : null}

        <form onSubmit={(e) => void handleSubmit(e)} style={{ display: "flex", flexDirection: "column", gap: 12 }}>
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
          <button type="submit" className="btn btn-primary" disabled={submitting}>
            {submitting ? "Signing in..." : "Sign In"}
          </button>
        </form>
      </section>
    </div>
  );
}
