import assert from "node:assert/strict";
import test from "node:test";
import { ApiClientError, fetchBackendHealth } from "../src/lib/api-client.ts";

test("fetchBackendHealth returns parsed health payload on HTTP 200", async () => {
  const mockPayload = {
    status: "ok",
    service: "cloudsleuth-backend",
    version: "0.1.0",
    environment: "test",
    timestamp: "2026-12-09T09:00:00Z",
    database: {
      status: "connected",
      latency_ms: 2.1,
      error: null,
    },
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
  assert.equal(result.database.latency_ms, 2.1);
});

test("fetchBackendHealth returns degraded payload on HTTP 503", async () => {
  const degradedPayload = {
    status: "degraded",
    service: "cloudsleuth-backend",
    version: "0.1.0",
    environment: "test",
    timestamp: "2026-12-09T09:00:00Z",
    database: {
      status: "disconnected",
      latency_ms: null,
      error: "connection refused",
    },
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
  assert.equal(result.database.status, "disconnected");
  assert.equal(result.database.error, "connection refused");
});

test("fetchBackendHealth throws ApiClientError on network failure", async () => {
  const failingFetch: typeof fetch = async () => {
    throw new TypeError("fetch failed");
  };

  await assert.rejects(
    () =>
      fetchBackendHealth({
        baseUrl: "http://localhost:8000",
        fetchImpl: failingFetch,
      }),
    (err: unknown) => {
      assert.ok(err instanceof ApiClientError);
      assert.equal(err.code, "network_error");
      return true;
    }
  );
});
