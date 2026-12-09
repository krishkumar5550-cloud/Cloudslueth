"use client";

import { useCallback, useEffect, useState } from "react";
import {
  ApiClientError,
  type BackendHealthResponse,
  fetchBackendHealth,
} from "@/lib/api-client";

type CheckState =
  | { kind: "loading" }
  | { kind: "loaded"; data: BackendHealthResponse }
  | { kind: "error"; message: string; code: string };

export function SystemStatusCard() {
  const [state, setState] = useState<CheckState>({ kind: "loading" });

  const runHealthCheck = useCallback(async () => {
    setState({ kind: "loading" });
    try {
      const data = await fetchBackendHealth();
      setState({ kind: "loaded", data });
    } catch (err) {
      if (err instanceof ApiClientError) {
        setState({ kind: "error", message: err.message, code: err.code });
        return;
      }
      setState({
        kind: "error",
        message: "Unexpected error while checking backend health.",
        code: "unknown_error",
      });
    }
  }, []);

  useEffect(() => {
    void runHealthCheck();
  }, [runHealthCheck]);

  return (
    <section
      aria-label="System Health"
      className="w-full max-w-xl rounded-xl border border-slate-800 bg-slate-900/70 p-6 shadow-lg"
    >
      <div className="flex items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-semibold text-slate-100">
            Foundation Health Check
          </h2>
          <p className="text-sm text-slate-400">
            Live connectivity between Next.js, FastAPI, and PostgreSQL
          </p>
        </div>
        <button
          type="button"
          onClick={() => void runHealthCheck()}
          disabled={state.kind === "loading"}
          className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-sm font-medium text-slate-100 transition hover:bg-slate-700 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {state.kind === "loading" ? "Checking..." : "Refresh"}
        </button>
      </div>

      <div className="mt-6 space-y-3 text-sm">
        {state.kind === "loading" && (
          <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-4 text-slate-300">
            Querying backend <code className="text-slate-100">/health</code> endpoint...
          </div>
        )}

        {state.kind === "error" && (
          <div className="rounded-lg border border-rose-900/70 bg-rose-950/40 p-4 text-rose-200">
            <p className="font-medium">Backend Unreachable ({state.code})</p>
            <p className="mt-1 text-rose-300/90">{state.message}</p>
          </div>
        )}

        {state.kind === "loaded" && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-3">
              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
                <span className="block text-xs uppercase tracking-wider text-slate-400">
                  Backend API
                </span>
                <span
                  className={`mt-1 inline-flex items-center gap-2 font-medium ${
                    state.data.status === "ok"
                      ? "text-emerald-400"
                      : "text-amber-400"
                  }`}
                >
                  {state.data.status === "ok" ? "Healthy" : "Degraded"}
                </span>
              </div>

              <div className="rounded-lg border border-slate-800 bg-slate-950/60 p-3.5">
                <span className="block text-xs uppercase tracking-wider text-slate-400">
                  PostgreSQL
                </span>
                <span
                  className={`mt-1 inline-flex items-center gap-2 font-medium ${
                    state.data.database.status === "connected"
                      ? "text-emerald-400"
                      : "text-rose-400"
                  }`}
                >
                  {state.data.database.status === "connected"
                    ? `Connected${
                        state.data.database.latency_ms !== null
                          ? ` (${state.data.database.latency_ms} ms)`
                          : ""
                      }`
                    : "Disconnected"}
                </span>
              </div>
            </div>

            {state.data.database.error && (
              <div className="rounded-lg border border-amber-900/70 bg-amber-950/40 p-3 text-xs text-amber-200">
                Database error: {state.data.database.error}
              </div>
            )}

            <dl className="grid grid-cols-2 gap-2 rounded-lg border border-slate-800/80 bg-slate-950/40 p-3 text-xs text-slate-400">
              <div>
                <dt className="text-slate-500">Service</dt>
                <dd className="text-slate-200">{state.data.service}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Environment</dt>
                <dd className="text-slate-200">{state.data.environment}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Version</dt>
                <dd className="text-slate-200">{state.data.version}</dd>
              </div>
              <div>
                <dt className="text-slate-500">Checked At</dt>
                <dd className="text-slate-200">
                  {new Date(state.data.timestamp).toLocaleTimeString()}
                </dd>
              </div>
            </dl>
          </div>
        )}
      </div>
    </section>
  );
}
