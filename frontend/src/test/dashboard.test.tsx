import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DashboardRoutes } from "../App";
import { voxguardApi } from "../api/client";
import { JobsPage } from "../pages/JobsPage";
import { WorkersInfraPage } from "../pages/WorkersInfraPage";
import type {
  DashboardOverviewResponse,
  PaginatedDashboardJobsResponse,
} from "../types/api";

const SAMPLE_OVERVIEW: DashboardOverviewResponse = {
  total_calls: 12,
  total_evaluations: 11,
  total_violations: 4,
  severity_counts: { critical: 2, high: 1, medium: 1, low: 0 },
  finding_source_counts: { deterministic: 3, llm: 1 },
  job_status_counts: {
    queued: 1,
    dispatched: 0,
    running: 1,
    retrying: 0,
    completed: 9,
    failed: 1,
    cancelled: 0,
  },
  outbox_status_counts: { pending: 1, published: 10, failed: 0 },
  workers_active: 2,
  workers_available: true,
  configured_worker_concurrency: 4,
  database_ok: true,
  redis_ok: true,
  activity_timeline: [{ bucket: "2026-12-03 10:00", calls: 12, evaluations: 11, violations: 4 }],
  recent_violations: [
    {
      id: "v-1",
      policy_id: "p-1",
      policy_name: "demo_credential_handling",
      policy_version: 1,
      rule_id: "rule_b1",
      severity: "critical",
      source: "deterministic",
      call_id: "11111111-1111-4111-8111-111111111111",
      turn_id: "22222222-2222-4222-8222-222222222222",
      char_start: 7,
      char_end: 21,
      evidence_snippet: "share your OTP",
      reasoning_summary: null,
      confidence: null,
      recommended_action: null,
      timestamp: "2026-12-03T10:05:00Z",
    },
  ],
  generated_at: "2026-12-03T10:06:00Z",
};

const SAMPLE_JOBS: PaginatedDashboardJobsResponse = {
  total: 2,
  limit: 15,
  offset: 0,
  items: [
    {
      id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1",
      call_id: "11111111-1111-4111-8111-111111111111",
      external_call_id: "call-failed-001",
      status: "failed",
      evaluation_mode: "combined",
      attempt_count: 3,
      max_attempts: 3,
      evaluation_id: null,
      error_category: "timeout",
      error_message: "LLM upstream timed out",
      failure_origin: "evaluation_provider",
      correlation_id: "corr-1",
      worker_id: null,
      queue_wait_ms: 42,
      execution_duration_ms: 30010,
      created_at: "2026-12-03T10:00:00Z",
      started_at: "2026-12-03T10:00:01Z",
      updated_at: "2026-12-03T10:00:31Z",
      completed_at: "2026-12-03T10:00:31Z",
      next_retry_at: null,
    },
    {
      id: "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2",
      call_id: "11111111-1111-4111-8111-111111111112",
      external_call_id: "call-done-002",
      status: "completed",
      evaluation_mode: "deterministic_only",
      attempt_count: 1,
      max_attempts: 3,
      evaluation_id: "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee",
      error_category: null,
      error_message: null,
      failure_origin: null,
      correlation_id: "corr-2",
      worker_id: null,
      queue_wait_ms: 15,
      execution_duration_ms: 12,
      created_at: "2026-12-03T10:01:00Z",
      started_at: "2026-12-03T10:01:00Z",
      updated_at: "2026-12-03T10:01:01Z",
      completed_at: "2026-12-03T10:01:01Z",
      next_retry_at: null,
    },
  ],
};

afterEach(() => {
  vi.restoreAllMocks();
});

describe("VoxGuard Operations Dashboard", () => {
  it("renders overview KPIs, real activity chart, and minimized violations", async () => {
    vi.spyOn(voxguardApi, "getAuthSession").mockResolvedValue({
      auth_required: false,
      authenticated: true,
      auth_mode: "open_local_demo",
      username: "local-demo",
      role: "operator",
    });
    vi.spyOn(voxguardApi, "getOverview").mockResolvedValue(SAMPLE_OVERVIEW);

    render(
      <MemoryRouter initialEntries={["/"]}>
        <DashboardRoutes />
      </MemoryRouter>,
    );

    expect(await screen.findByText("Total Calls Ingested")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
    expect(screen.getByText("share your OTP")).toBeInTheDocument();
    expect(screen.getByLabelText("Hourly calls, evaluations, and violations bar chart")).toBeInTheDocument();
  });

  it("shows API error banner cleanly when backend overview fails", async () => {
    vi.spyOn(voxguardApi, "getAuthSession").mockResolvedValue({
      auth_required: false,
      authenticated: true,
      auth_mode: "open_local_demo",
      username: "local-demo",
      role: "operator",
    });
    vi.spyOn(voxguardApi, "getOverview").mockRejectedValue(new Error("Backend unavailable"));

    render(
      <MemoryRouter initialEntries={["/"]}>
        <DashboardRoutes />
      </MemoryRouter>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("Backend unavailable");
  });

  it("enforces failed-job retry confirmation and disables retry for completed jobs", async () => {
    const getJobsSpy = vi.spyOn(voxguardApi, "getJobs").mockResolvedValue(SAMPLE_JOBS);
    const retrySpy = vi.spyOn(voxguardApi, "retryJob").mockResolvedValue({
      ...SAMPLE_JOBS.items[0],
      status: "queued",
      error_category: null,
    });

    render(
      <MemoryRouter initialEntries={["/jobs"]}>
        <Routes>
          <Route
            path="/jobs"
            element={<JobsPage pollingMs={null} refreshSignal={0} onSyncMeta={vi.fn()} />}
          />
        </Routes>
      </MemoryRouter>,
    );

    const retryButtons = await screen.findAllByRole("button", { name: "Retry" });
    expect(retryButtons[0]).toBeEnabled();
    expect(retryButtons[1]).toBeDisabled();

    fireEvent.click(retryButtons[0]);
    expect(await screen.findByRole("dialog")).toHaveTextContent("Confirm Failed Job Retry");
    fireEvent.click(screen.getByRole("button", { name: "Confirm Retry" }));

    await waitFor(() => {
      expect(retrySpy).toHaveBeenCalledWith("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1");
    });
    expect(getJobsSpy.mock.calls.length).toBeGreaterThanOrEqual(2);
  });

  it("renders login screen when auth_required=true and stores no secret in localStorage", async () => {
    vi.spyOn(voxguardApi, "getAuthSession").mockResolvedValue({
      auth_required: true,
      authenticated: false,
      auth_mode: "hmac_session_cookie",
      username: null,
      role: null,
    });
    const loginSpy = vi.spyOn(voxguardApi, "login").mockResolvedValue({
      auth_required: true,
      authenticated: true,
      auth_mode: "hmac_session_cookie",
      username: "operator",
      role: "operator",
    });
    vi.spyOn(voxguardApi, "getOverview").mockResolvedValue(SAMPLE_OVERVIEW);

    render(
      <MemoryRouter initialEntries={["/"]}>
        <DashboardRoutes />
      </MemoryRouter>,
    );

    expect(await screen.findByText("VoxGuard Operator Sign In")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Operator Username"), { target: { value: "operator" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "demo-secret" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign In" }));

    await waitFor(() => {
      expect(loginSpy).toHaveBeenCalledWith("operator", "demo-secret");
    });
    expect(window.localStorage.length).toBe(0);
    expect(await screen.findByText("Total Calls Ingested")).toBeInTheDocument();
  });

  it("clearly separates API readiness from unavailable Celery workers", async () => {
    vi.spyOn(voxguardApi, "getHealthLive").mockResolvedValue({
      status: "alive",
      app: "VoxGuard",
      version: "0.1.0",
      environment: "production",
    });
    vi.spyOn(voxguardApi, "getHealthReady").mockResolvedValue({
      status: "ready",
      database_ok: true,
      redis_ok: true,
      workers_available: false,
      workers_active: 0,
      details: { database: "ok", redis: "ok", workers: "unavailable" },
    });
    vi.spyOn(voxguardApi, "getOpsStatus").mockResolvedValue({
      database_ok: true,
      redis_ok: true,
      workers_active: 0,
      workers: [],
      evaluation_jobs_by_status: { queued: 2 },
      outbox_events_by_status: { published: 2 },
      evaluations_by_status_mode: {},
      semantic_failures_by_category: {},
      runtime_counters: { evaluation_job_retries_total: 0 },
    });

    render(
      <MemoryRouter>
        <WorkersInfraPage pollingMs={null} refreshSignal={0} onSyncMeta={vi.fn()} />
      </MemoryRouter>,
    );

    expect(await screen.findByRole("alert")).toHaveTextContent("API Ready, Workers Unavailable");
  });
});
