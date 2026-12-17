"use client";

export function LoadingPanel({ label = "Loading data..." }: { label?: string }) {
  return (
    <div
      role="status"
      aria-live="polite"
      className="rounded-sm border border-[#292F35] bg-[#171B1F] p-6 text-xs font-mono text-[#929BA5]"
    >
      {label}
    </div>
  );
}

export function ErrorPanel({
  title = "Request Failed",
  message,
  requestId,
  onRetry,
}: {
  title?: string;
  message: string;
  requestId?: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="flex flex-wrap items-center justify-between gap-4 rounded-sm border border-[#EF625C]/40 bg-[#EF625C]/10 p-4 text-xs"
    >
      <div>
        <p className="font-semibold text-[#EF625C]">{title}</p>
        <p className="mt-1 text-[#E8ECEF]/90">{message}</p>
        {requestId && (
          <p className="mt-1 font-mono text-[10px] text-[#929BA5]">
            Correlation ID: {requestId}
          </p>
        )}
      </div>
      {onRetry && (
        <button
          type="button"
          onClick={onRetry}
          className="rounded-sm border border-[#EF625C]/50 bg-[#171B1F] px-3 py-1.5 font-mono text-xs text-[#E8ECEF] hover:bg-[#292F35] focus:outline-none focus:ring-1 focus:ring-[#EF625C]"
        >
          Retry
        </button>
      )}
    </div>
  );
}

export function EmptyPanel({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="rounded-sm border border-[#292F35] bg-[#171B1F] p-6 text-center">
      <p className="text-sm font-medium text-[#E8ECEF]">{title}</p>
      <p className="mt-1 text-xs text-[#929BA5]">{description}</p>
    </div>
  );
}
