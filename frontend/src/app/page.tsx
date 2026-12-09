import { SystemStatusCard } from "@/components/SystemStatusCard";

export default function HomePage() {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center px-6 py-16">
      <div className="mb-8 max-w-xl text-center">
        <p className="text-xs font-semibold uppercase tracking-widest text-sky-400">
          Phase 1 · Engineering Foundation
        </p>
        <h1 className="mt-2 text-3xl font-bold tracking-tight text-slate-50 sm:text-4xl">
          CloudSleuth
        </h1>
        <p className="mt-3 text-sm text-slate-400">
          Infrastructure incident investigation and cloud cost intelligence
          platform.
        </p>
      </div>

      <SystemStatusCard />
    </main>
  );
}
