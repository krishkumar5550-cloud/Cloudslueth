import { getApiBaseUrl } from "./config.ts";

export interface DatabaseHealth {
  status: "connected" | "disconnected";
  latency_ms: number | null;
  error: string | null;
}

export interface BackendHealthResponse {
  status: "ok" | "degraded";
  service: string;
  version: string;
  environment: string;
  timestamp: string;
  database: DatabaseHealth;
}

export class ApiClientError extends Error {
  readonly statusCode?: number;
  readonly code: string;

  constructor(message: string, code: string, statusCode?: number) {
    super(message);
    this.name = "ApiClientError";
    this.code = code;
    this.statusCode = statusCode;
  }
}

export interface FetchHealthOptions {
  baseUrl?: string;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
}

export async function fetchBackendHealth(
  options: FetchHealthOptions = {}
): Promise<BackendHealthResponse> {
  const baseUrl = (options.baseUrl ?? getApiBaseUrl()).replace(/\/+$/, "");
  const timeoutMs = options.timeoutMs ?? 5000;
  const fetchFn = options.fetchImpl ?? fetch;

  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);

  try {
    const response = await fetchFn(`${baseUrl}/health`, {
      method: "GET",
      headers: {
        Accept: "application/json",
      },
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

    // Backend returns 200 when healthy and 503 when database is degraded, both with HealthResponse JSON.
    if (
      (response.ok || response.status === 503) &&
      payload.status &&
      payload.database
    ) {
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
    const message =
      error instanceof Error ? error.message : "Unknown network error.";
    throw new ApiClientError(
      `Unable to reach backend API: ${message}`,
      "network_error"
    );
  } finally {
    clearTimeout(timer);
  }
}
