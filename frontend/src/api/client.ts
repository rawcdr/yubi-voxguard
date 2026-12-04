import type {
  DashboardAuthSessionResponse,
  DashboardJobDetailResponse,
  DashboardJobItem,
  DashboardOverviewResponse,
  HealthResponse,
  OpsStatusResponse,
  PaginatedDashboardJobsResponse,
  PaginatedDashboardViolationsResponse,
  PaginatedPoliciesResponse,
  ReadinessResponse,
} from "../types/api";

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL ?? "").replace(/\/$/, "");

function readCookie(name: string): string | null {
  if (typeof document === "undefined" || !document.cookie) {
    return null;
  }
  const prefix = `${encodeURIComponent(name)}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

function buildUrl(path: string, params?: Record<string, string | number | undefined>): string {
  const url = `${API_BASE_URL}${path}`;
  if (!params) {
    return url;
  }
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== "") {
      sp.set(k, String(v));
    }
  }
  const qs = sp.toString();
  return qs ? `${url}?${qs}` : url;
}

async function requestJson<T>(
  path: string,
  options: RequestInit & { params?: Record<string, string | number | undefined> } = {},
): Promise<T> {
  const { params, headers, ...fetchOpts } = options;
  const method = (fetchOpts.method ?? "GET").toUpperCase();
  const extraHeaders: Record<string, string> = {};
  if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
    const csrf = readCookie("voxguard_csrf");
    if (csrf) {
      extraHeaders["X-CSRF-Token"] = csrf;
    }
  }
  const res = await fetch(buildUrl(path, params), {
    ...fetchOpts,
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...extraHeaders,
      ...(headers ?? {}),
    },
  });

  if (!res.ok) {
    if (
      res.status === 401 &&
      !path.startsWith("/api/v1/dashboard/auth/") &&
      typeof window !== "undefined"
    ) {
      window.dispatchEvent(new Event("voxguard:unauthorized"));
    }
    let detail = `Request failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (typeof body.detail === "string" && body.detail.trim()) {
        detail = body.detail;
      }
    } catch {
      // Ignore non-JSON error body cleanly
    }
    throw new ApiError(res.status, detail);
  }
  return (await res.json()) as T;
}

export const voxguardApi = {
  getAuthSession: (signal?: AbortSignal) =>
    requestJson<DashboardAuthSessionResponse>("/api/v1/dashboard/auth/session", { signal }),

  login: (username: string, password: string) =>
    requestJson<DashboardAuthSessionResponse>("/api/v1/dashboard/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    }),

  logout: () =>
    requestJson<DashboardAuthSessionResponse>("/api/v1/dashboard/auth/logout", {
      method: "POST",
    }),

  getOverview: (signal?: AbortSignal) =>
    requestJson<DashboardOverviewResponse>("/api/v1/dashboard/overview", { signal }),

  getJobs: (
    params: {
      status?: string;
      mode?: string;
      date_from?: string;
      date_to?: string;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal,
  ) =>
    requestJson<PaginatedDashboardJobsResponse>("/api/v1/dashboard/evaluation-jobs", {
      params,
      signal,
    }),

  getJobDetail: (jobId: string, signal?: AbortSignal) =>
    requestJson<DashboardJobDetailResponse>(`/api/v1/dashboard/evaluation-jobs/${jobId}`, {
      signal,
    }),

  retryJob: (jobId: string) =>
    requestJson<DashboardJobItem>(`/api/v1/evaluation-jobs/${jobId}/retry`, {
      method: "POST",
    }),

  getViolations: (
    params: {
      severity?: string;
      policy_id?: string;
      source?: string;
      date_from?: string;
      date_to?: string;
      limit?: number;
      offset?: number;
    },
    signal?: AbortSignal,
  ) =>
    requestJson<PaginatedDashboardViolationsResponse>("/api/v1/dashboard/violations", {
      params,
      signal,
    }),

  getPolicies: (params: { limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    requestJson<PaginatedPoliciesResponse>("/api/v1/policies", { params, signal }),

  getHealthLive: (signal?: AbortSignal) => requestJson<HealthResponse>("/health/live", { signal }),

  getHealthReady: async (signal?: AbortSignal): Promise<ReadinessResponse> => {
    const res = await fetch(buildUrl("/health/ready"), {
      credentials: "include",
      signal,
    });
    const data = (await res.json()) as ReadinessResponse;
    return data;
  },

  getOpsStatus: (signal?: AbortSignal) =>
    requestJson<OpsStatusResponse>("/api/v1/ops/status", { signal }),
};
