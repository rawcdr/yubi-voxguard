export type EvaluationJobStatus =
  | "queued"
  | "dispatched"
  | "running"
  | "retrying"
  | "completed"
  | "failed"
  | "cancelled";

export type EvaluationMode = "deterministic_only" | "combined";
export type Severity = "critical" | "high" | "medium" | "low";
export type FindingSource = "deterministic" | "llm";

export interface DashboardActivityPoint {
  bucket: string;
  calls: number;
  evaluations: number;
  violations: number;
}

export interface DashboardViolationSummary {
  id: string;
  policy_id: string;
  policy_name: string;
  policy_version: number;
  rule_id: string;
  severity: Severity;
  source: FindingSource;
  call_id: string;
  turn_id: string | null;
  char_start: number | null;
  char_end: number | null;
  evidence_snippet: string;
  reasoning_summary: string | null;
  confidence: number | null;
  recommended_action: string | null;
  timestamp: string;
}

export interface DashboardOverviewResponse {
  total_calls: number;
  total_evaluations: number;
  total_violations: number;
  severity_counts: Record<string, number>;
  finding_source_counts: Record<string, number>;
  job_status_counts: Record<string, number>;
  outbox_status_counts: Record<string, number>;
  workers_active: number;
  workers_available: boolean;
  configured_worker_concurrency: number;
  database_ok: boolean;
  redis_ok: boolean;
  activity_timeline: DashboardActivityPoint[];
  recent_violations: DashboardViolationSummary[];
  generated_at: string;
}

export interface DashboardJobItem {
  id: string;
  call_id: string;
  external_call_id: string | null;
  status: EvaluationJobStatus;
  evaluation_mode: EvaluationMode;
  attempt_count: number;
  max_attempts: number;
  evaluation_id: string | null;
  error_category: string | null;
  error_message: string | null;
  failure_origin: "dispatch" | "evaluation_provider" | null;
  correlation_id: string | null;
  worker_id: string | null;
  queue_wait_ms: number | null;
  execution_duration_ms: number | null;
  created_at: string;
  started_at: string | null;
  updated_at: string;
  completed_at: string | null;
  next_retry_at: string | null;
}

export interface PaginatedDashboardJobsResponse {
  items: DashboardJobItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface DashboardOutboxEventSummary {
  id: string;
  status: "pending" | "published" | "failed";
  attempt_count: number;
  last_error: string | null;
  available_at: string;
  published_at: string | null;
  created_at: string;
}

export interface DashboardLinkedEvaluationSummary {
  id: string;
  status: string;
  score: number;
  confidence: number;
  evaluation_mode: EvaluationMode;
  deterministic_status: string;
  semantic_status: string;
  violation_count: number;
  deterministic_violation_count: number;
  semantic_violation_count: number;
  llm_model: string | null;
  prompt_version: string | null;
  semantic_error_category: string | null;
  created_at: string;
}

export interface DashboardJobDetailResponse {
  job: DashboardJobItem;
  outbox_events: DashboardOutboxEventSummary[];
  evaluation: DashboardLinkedEvaluationSummary | null;
}

export interface PaginatedDashboardViolationsResponse {
  items: DashboardViolationSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface HealthResponse {
  status: string;
  app: string;
  version: string;
  environment: string;
}

export interface ReadinessResponse {
  status: string;
  database_ok: boolean;
  redis_ok: boolean;
  workers_available: boolean;
  workers_active: number;
  details: Record<string, string>;
}

export interface WorkerHeartbeat {
  worker_id: string;
  pid: number;
  queue?: string;
  concurrency?: number;
  updated_at: string;
}

export interface OpsStatusResponse {
  database_ok: boolean;
  redis_ok: boolean;
  workers_active: number;
  workers: WorkerHeartbeat[];
  evaluation_jobs_by_status: Record<string, number>;
  outbox_events_by_status: Record<string, number>;
  evaluations_by_status_mode: Record<string, number>;
  semantic_failures_by_category: Record<string, number>;
  runtime_counters: Record<string, unknown>;
}

export interface PolicyRuleConfig {
  rule_id: string;
  rule_type: string;
  description: string;
  enabled: boolean;
  scope: string;
  speakers: string[];
  case_sensitive: boolean;
  patterns: string[];
  keywords: string[];
  context_keywords: string[];
  excluded_context_keywords: string[];
  steps: Record<string, unknown>[];
}

export interface PolicyResponse {
  id: string;
  name: string;
  description: string;
  category: string;
  severity: Severity;
  enabled: boolean;
  version: number;
  rules: PolicyRuleConfig[];
  created_at: string;
  updated_at: string;
}

export interface PaginatedPoliciesResponse {
  items: PolicyResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface DashboardAuthSessionResponse {
  auth_required: boolean;
  authenticated: boolean;
  auth_mode: string;
  username: string | null;
  role: string | null;
}
