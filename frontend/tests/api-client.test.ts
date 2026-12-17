import assert from "node:assert/strict";
import test from "node:test";
import {
  ApiClientError,
  approveProposal,
  executeProposal,
  fetchBackendHealth,
  fetchCostIntelligence,
  fetchDeployments,
  fetchIncidents,
  fetchOverview,
  rejectProposal,
} from "../src/lib/api-client.ts";

test("fetchBackendHealth returns parsed health payload on HTTP 200", async () => {
  const mockPayload = {
    status: "ok",
    service: "cloudsleuth-backend",
    version: "0.1.0",
    environment: "test",
    timestamp: "2026-12-09T09:00:00Z",
    database: { status: "connected", latency_ms: 2.1, error: null },
  };

  const mockFetch: typeof fetch = async () =>
    new Response(JSON.stringify(mockPayload), {
      status: 200,
      headers: { "content-type": "application/json" },
    });

  const result = await fetchBackendHealth({
    baseUrl: "http://localhost:8000",
    fetchImpl: mockFetch,
  });

  assert.equal(result.status, "ok");
  assert.equal(result.database.status, "connected");
});

test("fetchBackendHealth returns degraded payload on HTTP 503", async () => {
  const degradedPayload = {
    status: "degraded",
    service: "cloudsleuth-backend",
    version: "0.1.0",
    environment: "test",
    timestamp: "2026-12-09T09:00:00Z",
    database: { status: "disconnected", latency_ms: null, error: "connection refused" },
  };

  const mockFetch: typeof fetch = async () =>
    new Response(JSON.stringify(degradedPayload), {
      status: 503,
      headers: { "content-type": "application/json" },
    });

  const result = await fetchBackendHealth({
    baseUrl: "http://localhost:8000",
    fetchImpl: mockFetch,
  });
  assert.equal(result.status, "degraded");
});

test("fetchBackendHealth throws ApiClientError on network failure", async () => {
  const failingFetch: typeof fetch = async () => {
    throw new TypeError("fetch failed");
  };

  await assert.rejects(
    () => fetchBackendHealth({ baseUrl: "http://localhost:8000", fetchImpl: failingFetch }),
    (err: unknown) => err instanceof ApiClientError && err.code === "network_error"
  );
});

test("fetchOverview retries transient 500 and parses response", async () => {
  let calls = 0;
  const mockFetch: typeof fetch = async () => {
    calls += 1;
    if (calls === 1) {
      return new Response(JSON.stringify({ detail: "temporary error" }), {
        status: 500,
        headers: { "content-type": "application/json" },
      });
    }
    return new Response(
      JSON.stringify({
        simulation_run_id: "run-1",
        run_name: "sim-1",
        total_cost_usd: 120.5,
        current_hourly_spend_usd: 0.45,
        estimated_daily_spend_usd: 10.8,
        active_incidents: 1,
        critical_incidents: 0,
        pending_remediation_approvals: 1,
        services_healthy: 10,
        services_degraded: 1,
        service_health: [],
        cost_series: [],
        traffic_series: [],
        compute_series: [],
      }),
      { status: 200, headers: { "content-type": "application/json" } }
    );
  };

  const res = await fetchOverview(
    { simulationRunId: "run-1", hours: 24 },
    { baseUrl: "http://localhost:8000", fetchImpl: mockFetch, retries: 1 }
  );
  assert.equal(calls, 2);
  assert.equal(res.total_cost_usd, 120.5);
});

test("fetchCostIntelligence, fetchDeployments, and fetchIncidents build query params", async () => {
  const seenUrls: string[] = [];
  const mockFetch: typeof fetch = async (input) => {
    seenUrls.push(String(input));
    return new Response(JSON.stringify([]), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };

  await fetchIncidents(
    { simulationRunId: "r1", severity: "critical", limit: 20 },
    { baseUrl: "http://localhost:8000", fetchImpl: mockFetch }
  );
  await fetchDeployments(
    { simulationRunId: "r1", serviceName: "catalog-api" },
    { baseUrl: "http://localhost:8000", fetchImpl: mockFetch }
  );
  await fetchCostIntelligence(
    { simulationRunId: "r1", hours: 72 },
    { baseUrl: "http://localhost:8000", fetchImpl: mockFetch }
  );

  assert.match(seenUrls[0], /\/api\/v1\/incidents\?simulation_run_id=r1&severity=critical&limit=20/);
  assert.match(seenUrls[1], /\/api\/v1\/telemetry\/deployments\?simulation_run_id=r1&service_name=catalog-api/);
  assert.match(seenUrls[2], /\/api\/v1\/telemetry\/costs\?simulation_run_id=r1&hours=72/);
});

test("remediation approve, reject, and execute send X-API-Key and handle 409", async () => {
  const seenHeaders: Array<string | null> = [];
  const mockFetch: typeof fetch = async (input, init) => {
    const h = new Headers(init?.headers);
    seenHeaders.push(h.get("X-API-Key"));
    if (String(input).endsWith("/execute")) {
      return new Response(JSON.stringify({ detail: "Already executed" }), {
        status: 409,
        headers: { "content-type": "application/json" },
      });
    }
    return new Response(JSON.stringify({ id: "p1", status: "approved" }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };

  const opts = { baseUrl: "http://localhost:8000", fetchImpl: mockFetch, apiKey: "secret-1" };
  const approved = await approveProposal("p1", "alice", opts);
  assert.equal(approved.status, "approved");

  await rejectProposal("p1", "bob", "no", opts);
  assert.deepEqual(seenHeaders, ["secret-1", "secret-1"]);

  await assert.rejects(
    () => executeProposal("p1", "alice", opts),
    (err: unknown) => err instanceof ApiClientError && err.statusCode === 409
  );
});
