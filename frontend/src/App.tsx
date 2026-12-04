import { useCallback, useEffect, useState } from "react";
import { BrowserRouter, Route, Routes, useLocation } from "react-router-dom";
import { voxguardApi } from "./api/client";
import { Layout } from "./components/Layout";
import { ErrorBanner, LoadingState } from "./components/States";
import { JobDetailPage } from "./pages/JobDetailPage";
import { JobsPage } from "./pages/JobsPage";
import { LoginPage } from "./pages/LoginPage";
import { OverviewPage } from "./pages/OverviewPage";
import { PoliciesPage } from "./pages/PoliciesPage";
import { ViolationsPage } from "./pages/ViolationsPage";
import { WorkersInfraPage } from "./pages/WorkersInfraPage";
import type { DashboardAuthSessionResponse } from "./types/api";

function getPageTitle(pathname: string): string {
  if (pathname === "/") return "Platform Overview";
  if (pathname === "/jobs") return "Evaluation Jobs";
  if (pathname.startsWith("/jobs/")) return "Evaluation Job Details";
  if (pathname === "/violations") return "Violations & Audit Findings";
  if (pathname === "/infrastructure") return "Workers & Infrastructure";
  if (pathname === "/policies") return "Configured Safety Policies";
  return "VoxGuard Operations";
}

export function DashboardRoutes() {
  const location = useLocation();
  const [pollingMs, setPollingMs] = useState<number | null>(15000);
  const [refreshSignal, setRefreshSignal] = useState(0);
  const [lastRefreshedAt, setLastRefreshedAt] = useState<Date | null>(null);
  const [refreshing, setRefreshing] = useState(false);

  const [session, setSession] = useState<DashboardAuthSessionResponse | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [authError, setAuthError] = useState<string | null>(null);

  const loadSession = useCallback(async () => {
    setAuthLoading(true);
    setAuthError(null);
    try {
      const s = await voxguardApi.getAuthSession();
      setSession(s);
    } catch (err: unknown) {
      setAuthError(err instanceof Error ? err.message : "Unable to check dashboard session");
    } finally {
      setAuthLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSession();
  }, [loadSession]);

  useEffect(() => {
    const onUnauthorized = () => {
      setSession((prev) => (prev ? { ...prev, authenticated: false, username: null } : prev));
    };
    window.addEventListener("voxguard:unauthorized", onUnauthorized);
    return () => {
      window.removeEventListener("voxguard:unauthorized", onUnauthorized);
    };
  }, []);

  const handleSyncMeta = useCallback((refreshedAt: Date | null, isRefreshing: boolean) => {
    setLastRefreshedAt(refreshedAt);
    setRefreshing(isRefreshing);
  }, []);

  const handleLogout = async () => {
    try {
      const nextSession = await voxguardApi.logout();
      setSession(nextSession);
    } catch {
      await loadSession();
    }
  };

  if (authLoading) {
    return (
      <div style={{ padding: 24 }}>
        <LoadingState message="Verifying operator session..." />
      </div>
    );
  }

  if (authError && !session) {
    return (
      <div style={{ padding: 24, maxWidth: 640, margin: "40px auto" }}>
        <ErrorBanner message={authError} onRetry={() => void loadSession()} />
      </div>
    );
  }

  if (session?.auth_required && !session.authenticated) {
    return <LoginPage onSuccess={(nextSess) => setSession(nextSess)} />;
  }

  const pageProps = {
    pollingMs,
    refreshSignal,
    onSyncMeta: handleSyncMeta,
  };

  return (
    <Layout
      title={getPageTitle(location.pathname)}
      pollingMs={pollingMs}
      onPollingChange={setPollingMs}
      lastRefreshedAt={lastRefreshedAt}
      refreshing={refreshing}
      onManualRefresh={() => setRefreshSignal((n) => n + 1)}
      session={session}
      onLogout={() => void handleLogout()}
    >
      <Routes>
        <Route path="/" element={<OverviewPage {...pageProps} />} />
        <Route path="/jobs" element={<JobsPage {...pageProps} />} />
        <Route path="/jobs/:jobId" element={<JobDetailPage {...pageProps} />} />
        <Route path="/violations" element={<ViolationsPage {...pageProps} />} />
        <Route path="/infrastructure" element={<WorkersInfraPage {...pageProps} />} />
        <Route path="/policies" element={<PoliciesPage {...pageProps} />} />
      </Routes>
    </Layout>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <DashboardRoutes />
    </BrowserRouter>
  );
}
