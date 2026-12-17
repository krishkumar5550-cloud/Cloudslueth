"use client";

import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import {
  fetchBackendHealth,
  fetchCurrentUser,
  fetchSimulationRuns,
  logoutUser,
} from "@/lib/api-client";
import type { BackendHealthResponse, SimulationRun, UserProfile } from "@/lib/types";

interface SimulationContextValue {
  runs: SimulationRun[];
  selectedRunId: string | null;
  setSelectedRunId: (id: string | null) => void;
  health: BackendHealthResponse | null;
  healthError: string | null;
  user: UserProfile | null;
  authLoading: boolean;
  operatorName: string;
  setOperatorName: (name: string) => void;
  apiKey: string;
  setApiKey: (key: string) => void;
  refreshShell: () => Promise<void>;
  handleLogout: () => Promise<void>;
}

const SimulationContext = createContext<SimulationContextValue | null>(null);

export function SimulationProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const [runs, setRuns] = useState<SimulationRun[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [health, setHealth] = useState<BackendHealthResponse | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [user, setUser] = useState<UserProfile | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [operatorName, setOperatorName] = useState<string>("oncall.operator");
  const [apiKey, setApiKey] = useState<string>("");

  const refreshShell = useCallback(async () => {
    try {
      const h = await fetchBackendHealth();
      setHealth(h);
      setHealthError(null);
    } catch (err) {
      setHealth(null);
      setHealthError(err instanceof Error ? err.message : "Backend unreachable");
    }

    try {
      const me = await fetchCurrentUser();
      setUser(me);
      setOperatorName(me.email);

      const runList = await fetchSimulationRuns();
      setRuns(runList);
      setSelectedRunId((prev) => {
        if (prev && runList.some((r) => r.id === prev)) return prev;
        return runList.length > 0 ? runList[0].id : null;
      });
    } catch {
      setUser(null);
      setRuns([]);
    } finally {
      setAuthLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshShell();
  }, [refreshShell]);

  useEffect(() => {
    const isPublicAuthRoute =
      pathname === "/login" ||
      pathname === "/verify-email" ||
      pathname === "/reset-password";
    if (!authLoading && !user && !isPublicAuthRoute) {
      router.replace("/login");
    }
  }, [authLoading, user, pathname, router]);

  const handleLogout = useCallback(async () => {
    try {
      await logoutUser();
    } catch {
      // Clear local state regardless
    }
    setUser(null);
    setRuns([]);
    router.replace("/login");
  }, [router]);

  return (
    <SimulationContext.Provider
      value={{
        runs,
        selectedRunId,
        setSelectedRunId,
        health,
        healthError,
        user,
        authLoading,
        operatorName,
        setOperatorName,
        apiKey,
        setApiKey,
        refreshShell,
        handleLogout,
      }}
    >
      {children}
    </SimulationContext.Provider>
  );
}

export function useSimulation(): SimulationContextValue {
  const ctx = useContext(SimulationContext);
  if (!ctx) {
    throw new Error("useSimulation must be used inside SimulationProvider");
  }
  return ctx;
}
