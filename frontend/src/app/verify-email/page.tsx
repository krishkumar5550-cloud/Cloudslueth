"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";
import { verifyEmailToken } from "@/lib/api-client";

function VerifyEmailInner() {
  const params = useSearchParams();
  const token = params.get("token") ?? "";
  const [status, setStatus] = useState<"verifying" | "ok" | "err">("verifying");
  const [message, setMessage] = useState("Verifying email token...");

  useEffect(() => {
    if (!token) {
      setStatus("err");
      setMessage("Missing verification token.");
      return;
    }
    let cancelled = false;
    void (async () => {
      try {
        const res = await verifyEmailToken(token);
        if (!cancelled) {
          setStatus("ok");
          setMessage(res.message);
        }
      } catch (err) {
        if (!cancelled) {
          setStatus("err");
          setMessage(err instanceof Error ? err.message : "Email verification failed.");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [token]);

  return (
    <div className="flex min-h-screen items-center justify-center px-4 py-12">
      <div className="w-full max-w-md rounded-sm border border-[#292F35] bg-[#171B1F] p-6 text-xs space-y-4">
        <h1 className="text-sm font-semibold text-[#E8ECEF]">Email Verification</h1>
        <div
          className={`rounded-sm border px-3 py-2 ${
            status === "ok"
              ? "border-[#54B98B]/40 bg-[#54B98B]/10 text-[#54B98B]"
              : status === "err"
              ? "border-[#EF625C]/40 bg-[#EF625C]/10 text-[#EF625C]"
              : "border-[#292F35] bg-[#111417] text-[#929BA5]"
          }`}
        >
          {message}
        </div>
        <Link
          href="/login"
          className="inline-block rounded-sm border border-[#54B98B]/60 bg-[#54B98B]/15 px-3 py-1.5 font-mono text-xs text-[#54B98B]"
        >
          Return to Sign In
        </Link>
      </div>
    </div>
  );
}

export default function VerifyEmailPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center font-mono text-xs text-[#929BA5]">
          Loading verification...
        </div>
      }
    >
      <VerifyEmailInner />
    </Suspense>
  );
}
