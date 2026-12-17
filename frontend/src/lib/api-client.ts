import { getApiBaseUrl } from "./config.ts";
import type {
  AdminUser,
  AllowlistedAction,
  AnomalyEvidence,
  BackendHealthResponse,
  CostIntelligenceResponse,
  DatasetPreview,
  DemoSeedResponse,
  DeploymentDetail,
  EmailActionResponse,
  ImportedDataset,
  Incident,
  IncidentContext,
  Investigation,
  InvestigationEvidence,
  InvestigationReport,
  OverviewResponse,
  RemediationExecution,
  RemediationProposal,
  RemediationProposalDetail,
  RoleAuditEntry,
  SecurityAuditEntry,
  SimulationRun,
  UserProfile,
} from "./types.ts";

export type { BackendHealthResponse } from "./types.ts";

export class ApiClientError extends Error {
  readonly statusCode?: number;
  readonly code: string;
  readonly requestId?: string;
  readonly timestamp?: string;
  readonly fieldErrors?: Record<string, string>;

  constructor(
    message: string,
    code: string,
    statusCode?: number,
    requestId?: string,
    timestamp?: string,
    fieldErrors?: Record<string, string>
  ) {
    super(message);
    this.name = "ApiClientError";
    this.code = code;
    this.statusCode = statusCode;
    this.requestId = requestId;
    this.timestamp = timestamp;
    this.fieldErrors = fieldErrors;
  }
}

export interface RequestOptions {
  baseUrl?: string;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
  apiKey?: string;
  retries?: number;
}

const MUTATING_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

function readCsrfCookie(): string | null {
  if (typeof document === "undefined") return null;
  const match = document.cookie
    .split(";")
    .map((c) => c.trim())
    .find((c) => c.startsWith("cloudsleuth_csrf="));
  return match ? decodeURIComponent(match.slice("cloudsleuth_csrf=".length)) : null;
}

function generateRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(16).slice(2, 10)}`;
}

async function requestJson<T>(
  path: string,
  init: RequestInit = {},
  options: RequestOptions = {}
): Promise<T> {
  const baseUrl = (options.baseUrl ?? getApiBaseUrl()).replace(/\/+$/, "");
  const timeoutMs = options.timeoutMs ?? 15000;
  const fetchFn = options.fetchImpl ?? fetch;
  const method = (init.method ?? "GET").toUpperCase();
  const maxRetries = options.retries ?? (method === "GET" ? 1 : 0);

  let lastError: ApiClientError | null = null;

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);

    try {
      const headers = new Headers(init.headers);
      headers.set("Accept", "application/json");
      if (!headers.has("X-Request-ID")) {
        headers.set("X-Request-ID", generateRequestId());
      }
      if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
        headers.set("Content-Type", "application/json");
      }
      if (options.apiKey) {
        headers.set("X-API-Key", options.apiKey);
      }
      if (MUTATING_METHODS.has(method) && !headers.has("X-CSRF-Token")) {
        const csrf = readCsrfCookie();
        if (csrf) {
          headers.set("X-CSRF-Token", csrf);
        }
      }

      const response = await fetchFn(`${baseUrl}${path}`, {
        ...init,
        method,
        headers,
        credentials: "include",
        cache: "no-store",
        signal: controller.signal,
      });

      const contentType = response.headers.get("content-type") ?? "";
      const isJson = contentType.includes("application/json");

      if (!response.ok) {
        let message = `Request failed with HTTP ${response.status}.`;
        let code = "http_error";
        let requestId = response.headers.get("X-Request-ID") ?? undefined;
        let timestamp: string | undefined;
        let fieldErrors: Record<string, string> | undefined;
        if (isJson) {
          const errBody = (await response.json()) as {
            detail?: string;
            error?: {
              message?: string;
              code?: string;
              request_id?: string;
              timestamp?: string;
              details?: Array<{ field?: string; msg?: string }>;
            };
          };
          if (errBody.error?.message) {
            message = errBody.error.message;
            code = errBody.error.code ?? code;
            requestId = errBody.error.request_id ?? requestId;
            timestamp = errBody.error.timestamp;
            if (Array.isArray(errBody.error.details)) {
              const mapped: Record<string, string> = {};
              for (const d of errBody.error.details) {
                if (d.field && d.msg && !mapped[d.field]) {
                  mapped[d.field] = d.msg;
                }
              }
              if (Object.keys(mapped).length > 0) {
                fieldErrors = mapped;
              }
            }
          } else if (errBody.detail) {
            message = errBody.detail;
          }
        }
        const err = new ApiClientError(
          message,
          code,
          response.status,
          requestId,
          timestamp,
          fieldErrors
        );
        if (response.status >= 500 && attempt < maxRetries) {
          lastError = err;
          continue;
        }
        throw err;
      }

      if (!isJson) {
        throw new ApiClientError(
          `Unexpected response content-type from backend (${response.status}).`,
          "invalid_response",
          response.status
        );
      }

      return (await response.json()) as T;
    } catch (error) {
      if (error instanceof ApiClientError) {
        throw error;
      }
      if (error instanceof Error && error.name === "AbortError") {
        lastError = new ApiClientError(
          `Request timed out after ${timeoutMs}ms.`,
          "timeout"
        );
      } else {
        const message =
          error instanceof Error ? error.message : "Unknown network error.";
        lastError = new ApiClientError(
          `Unable to reach backend API: ${message}`,
          "network_error"
        );
      }
      if (attempt >= maxRetries) {
        throw lastError;
      }
    } finally {
      clearTimeout(timer);
    }
  }

  throw lastError ?? new ApiClientError("Request failed.", "unknown_error");
}

export async function fetchBackendHealth(
  options: RequestOptions = {}
): Promise<BackendHealthResponse> {
  const baseUrl = (options.baseUrl ?? getApiBaseUrl()).replace(/\/+$/, "");
  const timeoutMs = options.timeoutMs ?? 5000;
  const fetchFn = options.fetchImpl ?? fetch;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const response = await fetchFn(`${baseUrl}/health`, {
      method: "GET",
      headers: { Accept: "application/json" },
      cache: "no-store",
      signal: controller.signal,
    });

    const contentType = response.headers.get("content-type") ?? "";
    if (!contentType.includes("application/json")) {
      throw new ApiClientError(
        `Unexpected response content-type from backend (${response.status}).`,
        "invalid_response",
        response.status
      );
    }

    const payload = (await response.json()) as Partial<BackendHealthResponse>;
    if ((response.ok || response.status === 503) && payload.status && payload.database) {
      return payload as BackendHealthResponse;
    }

    throw new ApiClientError(
      `Backend health check failed with HTTP ${response.status}.`,
      "http_error",
      response.status
    );
  } catch (error) {
    if (error instanceof ApiClientError) {
      throw error;
    }
    if (error instanceof Error && error.name === "AbortError") {
      throw new ApiClientError(
        `Backend health check timed out after ${timeoutMs}ms.`,
        "timeout"
      );
    }
    const message = error instanceof Error ? error.message : "Unknown network error.";
    throw new ApiClientError(
      `Unable to reach backend API: ${message}`,
      "network_error"
    );
  } finally {
    clearTimeout(timer);
  }
}

export function fetchSimulationRuns(options?: RequestOptions): Promise<SimulationRun[]> {
  return requestJson<SimulationRun[]>("/api/v1/telemetry/runs", {}, options);
}

export function fetchOverview(
  params: { simulationRunId?: string | null; hours?: number | null } = {},
  options?: RequestOptions
): Promise<OverviewResponse> {
  const qs = new URLSearchParams();
  if (params.simulationRunId) qs.set("simulation_run_id", params.simulationRunId);
  if (params.hours) qs.set("hours", String(params.hours));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<OverviewResponse>(`/api/v1/telemetry/overview${suffix}`, {}, options);
}

export function fetchCostIntelligence(
  params: { simulationRunId?: string | null; hours?: number | null } = {},
  options?: RequestOptions
): Promise<CostIntelligenceResponse> {
  const qs = new URLSearchParams();
  if (params.simulationRunId) qs.set("simulation_run_id", params.simulationRunId);
  if (params.hours) qs.set("hours", String(params.hours));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<CostIntelligenceResponse>(`/api/v1/telemetry/costs${suffix}`, {}, options);
}

export function fetchDeployments(
  params: {
    simulationRunId?: string | null;
    serviceName?: string;
    limit?: number;
    offset?: number;
  } = {},
  options?: RequestOptions
): Promise<DeploymentDetail[]> {
  const qs = new URLSearchParams();
  if (params.simulationRunId) qs.set("simulation_run_id", params.simulationRunId);
  if (params.serviceName) qs.set("service_name", params.serviceName);
  if (params.limit !== undefined) qs.set("limit", String(params.limit));
  if (params.offset !== undefined) qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<DeploymentDetail[]>(`/api/v1/telemetry/deployments${suffix}`, {}, options);
}

export function fetchIncidents(
  params: {
    simulationRunId?: string | null;
    severity?: string;
    serviceName?: string;
    limit?: number;
    offset?: number;
  } = {},
  options?: RequestOptions
): Promise<Incident[]> {
  const qs = new URLSearchParams();
  if (params.simulationRunId) qs.set("simulation_run_id", params.simulationRunId);
  if (params.severity) qs.set("severity", params.severity);
  if (params.serviceName) qs.set("service_name", params.serviceName);
  if (params.limit !== undefined) qs.set("limit", String(params.limit));
  if (params.offset !== undefined) qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<Incident[]>(`/api/v1/incidents${suffix}`, {}, options);
}

export function fetchIncidentEvidence(
  incidentId: string,
  options?: RequestOptions
): Promise<AnomalyEvidence[]> {
  return requestJson<AnomalyEvidence[]>(`/api/v1/incidents/${incidentId}/evidence`, {}, options);
}

export function fetchIncidentContext(
  incidentId: string,
  options?: RequestOptions
): Promise<IncidentContext> {
  return requestJson<IncidentContext>(`/api/v1/incidents/${incidentId}/context`, {}, options);
}

export function fetchIncidentInvestigations(
  incidentId: string,
  options?: RequestOptions
): Promise<Investigation[]> {
  return requestJson<Investigation[]>(`/api/v1/incidents/${incidentId}/investigations`, {}, options);
}

export function fetchInvestigations(
  params: { simulationRunId?: string | null; limit?: number } = {},
  options?: RequestOptions
): Promise<Investigation[]> {
  const qs = new URLSearchParams();
  if (params.simulationRunId) qs.set("simulation_run_id", params.simulationRunId);
  if (params.limit !== undefined) qs.set("limit", String(params.limit));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<Investigation[]>(`/api/v1/investigations${suffix}`, {}, options);
}

export function startInvestigation(
  incidentId: string,
  force = false,
  options?: RequestOptions
): Promise<Investigation> {
  return requestJson<Investigation>(
    "/api/v1/investigations",
    {
      method: "POST",
      body: JSON.stringify({ incident_id: incidentId, force }),
    },
    options
  );
}

export function fetchInvestigationReport(
  investigationId: string,
  options?: RequestOptions
): Promise<InvestigationReport> {
  return requestJson<InvestigationReport>(
    `/api/v1/investigations/${investigationId}/report`,
    {},
    options
  );
}

export function fetchInvestigationEvidence(
  investigationId: string,
  options?: RequestOptions
): Promise<InvestigationEvidence[]> {
  return requestJson<InvestigationEvidence[]>(
    `/api/v1/investigations/${investigationId}/evidence`,
    {},
    options
  );
}

export function fetchAllowlistedActions(options?: RequestOptions): Promise<AllowlistedAction[]> {
  return requestJson<AllowlistedAction[]>("/api/v1/remediation/actions", {}, options);
}

export function fetchProposals(
  params: {
    simulationRunId?: string | null;
    status?: string;
    limit?: number;
    offset?: number;
  } = {},
  options?: RequestOptions
): Promise<RemediationProposal[]> {
  const qs = new URLSearchParams();
  if (params.simulationRunId) qs.set("simulation_run_id", params.simulationRunId);
  if (params.status) qs.set("status", params.status);
  if (params.limit !== undefined) qs.set("limit", String(params.limit));
  if (params.offset !== undefined) qs.set("offset", String(params.offset));
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  return requestJson<RemediationProposal[]>(`/api/v1/remediation/proposals${suffix}`, {}, options);
}

export function fetchProposalDetail(
  proposalId: string,
  options?: RequestOptions
): Promise<RemediationProposalDetail> {
  return requestJson<RemediationProposalDetail>(
    `/api/v1/remediation/proposals/${proposalId}`,
    {},
    options
  );
}

export function createProposal(
  investigationId: string,
  options?: RequestOptions
): Promise<RemediationProposal> {
  return requestJson<RemediationProposal>(
    "/api/v1/remediation/proposals",
    {
      method: "POST",
      body: JSON.stringify({ investigation_id: investigationId }),
    },
    options
  );
}

export function approveProposal(
  proposalId: string,
  approvedBy: string,
  options?: RequestOptions
): Promise<RemediationProposal> {
  return requestJson<RemediationProposal>(
    `/api/v1/remediation/proposals/${proposalId}/approve`,
    {
      method: "POST",
      body: JSON.stringify({ approved_by: approvedBy }),
    },
    options
  );
}

export function rejectProposal(
  proposalId: string,
  rejectedBy: string,
  reason?: string,
  options?: RequestOptions
): Promise<RemediationProposal> {
  return requestJson<RemediationProposal>(
    `/api/v1/remediation/proposals/${proposalId}/reject`,
    {
      method: "POST",
      body: JSON.stringify({ rejected_by: rejectedBy, reason }),
    },
    options
  );
}

export function executeProposal(
  proposalId: string,
  actor: string,
  options?: RequestOptions
): Promise<RemediationExecution> {
  return requestJson<RemediationExecution>(
    `/api/v1/remediation/proposals/${proposalId}/execute`,
    {
      method: "POST",
      body: JSON.stringify({ actor }),
    },
    options
  );
}


export function registerUser(
  payload: {
    email: string;
    full_name: string;
    password: string;
    confirm_password?: string;
    requested_role?: string;
  },
  options?: RequestOptions
): Promise<UserProfile> {
  return requestJson<UserProfile>(
    "/api/v1/auth/register",
    { method: "POST", body: JSON.stringify(payload) },
    options
  );
}

export function verifyEmailToken(
  token: string,
  options?: RequestOptions
): Promise<{ status: string; message: string }> {
  return requestJson<{ status: string; message: string }>(
    "/api/v1/auth/verify-email",
    { method: "POST", body: JSON.stringify({ token }) },
    options
  );
}

export function resendVerificationEmail(
  email: string,
  options?: RequestOptions
): Promise<EmailActionResponse> {
  return requestJson<EmailActionResponse>(
    "/api/v1/auth/resend-verification",
    { method: "POST", body: JSON.stringify({ email }) },
    options
  );
}

export function forgotPassword(
  email: string,
  options?: RequestOptions
): Promise<EmailActionResponse> {
  return requestJson<EmailActionResponse>(
    "/api/v1/auth/forgot-password",
    { method: "POST", body: JSON.stringify({ email }) },
    options
  );
}

export function validateResetToken(
    token: string,
    options?: RequestOptions
): Promise<{ status: string; message: string }> {
    return requestJson<{ status: string; message: string }>(
        "/api/v1/auth/validate-reset-token",
        { method: "POST", body: JSON.stringify({ token }) },
        options
    );
}

export function resetPasswordWithToken(
  payload: { token: string; new_password: string; confirm_password: string },
  options?: RequestOptions
): Promise<{ status: string; message: string }> {
  return requestJson<{ status: string; message: string }>(
    "/api/v1/auth/reset-password",
    { method: "POST", body: JSON.stringify(payload) },
    options
  );
}

export function loginUser(
  payload: { email: string; password: string },
  options?: RequestOptions
): Promise<UserProfile> {
  return requestJson<UserProfile>(
    "/api/v1/auth/login",
    { method: "POST", body: JSON.stringify(payload) },
    options
  );
}

export function logoutUser(options?: RequestOptions): Promise<{ status: string }> {
  return requestJson<{ status: string }>(
    "/api/v1/auth/logout",
    { method: "POST" },
    options
  );
}

export function fetchCurrentUser(options?: RequestOptions): Promise<UserProfile> {
  return requestJson<UserProfile>("/api/v1/auth/me", {}, { ...options, retries: 0 });
}

export function fetchAdminUsers(options?: RequestOptions): Promise<AdminUser[]> {
  return requestJson<AdminUser[]>("/api/v1/auth/users", {}, options);
}

export function fetchRoleAuditLogs(options?: RequestOptions): Promise<RoleAuditEntry[]> {
  return requestJson<RoleAuditEntry[]>("/api/v1/auth/role-audit", {}, options);
}

export function fetchSecurityAuditLogs(options?: RequestOptions): Promise<SecurityAuditEntry[]> {
  return requestJson<SecurityAuditEntry[]>("/api/v1/auth/security-audit", {}, options);
}

export function approveRoleRequest(userId: string, options?: RequestOptions): Promise<AdminUser> {
  return requestJson<AdminUser>(
    `/api/v1/auth/users/${userId}/role-request/approve`,
    { method: "POST", body: JSON.stringify({}) },
    options
  );
}

export function rejectRoleRequest(userId: string, options?: RequestOptions): Promise<AdminUser> {
  return requestJson<AdminUser>(
    `/api/v1/auth/users/${userId}/role-request/reject`,
    { method: "POST", body: JSON.stringify({}) },
    options
  );
}

export function fetchImportedDatasets(
  limit = 50,
  options?: RequestOptions
): Promise<ImportedDataset[]> {
  return requestJson<ImportedDataset[]>(`/api/v1/datasets?limit=${limit}`, {}, options);
}

export function previewPublicDataset(
  formData: FormData,
  options?: RequestOptions
): Promise<DatasetPreview> {
  return requestJson<DatasetPreview>(
    "/api/v1/datasets/preview",
    { method: "POST", body: formData },
    { timeoutMs: 30000, ...options }
  );
}

export function importPublicDataset(
  formData: FormData,
  options?: RequestOptions
): Promise<ImportedDataset> {
  return requestJson<ImportedDataset>(
    "/api/v1/datasets/import",
    { method: "POST", body: formData },
    { timeoutMs: 120000, ...options }
  );
}

export function deleteImportedDataset(
  datasetId: string,
  options?: RequestOptions
): Promise<{ status: string; dataset_id: string }> {
  return requestJson<{ status: string; dataset_id: string }>(
    `/api/v1/datasets/${datasetId}`,
    { method: "DELETE" },
    options
  );
}

export function deleteSimulationRun(
  runId: string,
  options?: RequestOptions
): Promise<{ status: string; simulation_run_id: string }> {
  return requestJson<{ status: string; simulation_run_id: string }>(
    `/api/v1/datasets/runs/${runId}`,
    { method: "DELETE" },
    options
  );
}

export function seedDemoDataset(options?: RequestOptions): Promise<DemoSeedResponse> {
  return requestJson<DemoSeedResponse>(
    "/api/v1/datasets/seed-demo",
    { method: "POST", body: JSON.stringify({}) },
    { timeoutMs: 120000, ...options }
  );
}

export function runDetectionForRun(
  simulationRunId: string,
  options?: RequestOptions
): Promise<{ detection_run_id: string; incidents_detected: number; evidence_count: number }> {
  return requestJson<{ detection_run_id: string; incidents_detected: number; evidence_count: number }>(
    "/api/v1/detection/run",
    { method: "POST", body: JSON.stringify({ simulation_run_id: simulationRunId }) },
    { timeoutMs: 60000, ...options }
  );
}

export function updateUserRole(
  userId: string,
  roleName: string,
  options?: RequestOptions
): Promise<AdminUser> {
  return requestJson<AdminUser>(
    `/api/v1/auth/users/${userId}/role`,
    { method: "PATCH", body: JSON.stringify({ role_name: roleName }) },
    options
  );
}

export function updateUserStatus(
  userId: string,
  isActive: boolean,
  options?: RequestOptions
): Promise<AdminUser> {
  return requestJson<AdminUser>(
    `/api/v1/auth/users/${userId}/status`,
    { method: "PATCH", body: JSON.stringify({ is_active: isActive }) },
    options
  );
}
