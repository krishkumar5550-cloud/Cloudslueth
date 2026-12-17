"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState, type FormEvent } from "react";
import { resetPasswordWithToken, validateResetToken } from "@/lib/api-client";

function ResetPasswordInner() {
  const params = useSearchParams();
  const token = params.get("token") ?? "";
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [showNew, setShowNew] = useState(false);
  const [showConfirm, setShowConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [validating, setValidating] = useState(true);

  useEffect(() => {
    if (!token) {
      setValidating(false);
      setError("Missing password reset token.");
      return;
    }
    validateResetToken(token)
      .then(() => setValidating(false))
      .catch((err) => {
        setValidating(false);
        setError(err instanceof Error ? err.message : "Password reset link is invalid or has expired.");
      });
  }, [token]);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccess(null);
    if (!token) {
      setError("Missing password reset token.");
      return;
    }
    if (newPassword.length < 8 || newPassword.length > 20) {
      setError("Password must be between 8 and 20 characters.");
      return;
    }
    if (!newPassword.trim()) {
      setError("Password cannot be blank.");
      return;
    }
    if (newPassword !== confirmPassword) {
      setError("Passwords do not match.");
      return;
    }
    setBusy(true);
    try {
      const res = await resetPasswordWithToken({
        token,
        new_password: newPassword,
        confirm_password: confirmPassword,
      });
      setSuccess(res.message);
      setNewPassword("");
      setConfirmPassword("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Password reset failed.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-screen items-center justify-center px-4 py-12">
      <div className="w-full max-w-md rounded-sm border border-[#292F35] bg-[#171B1F] p-6 text-xs space-y-4">
        <h1 className="text-sm font-semibold text-[#E8ECEF]">Reset Password</h1>
        {error && (
          <div className="rounded-sm border border-[#EF625C]/40 bg-[#EF625C]/10 px-3 py-2 text-[#EF625C]">
            {error}
          </div>
        )}
        {validating ? (
          <p className="text-[#929BA5]">Validating password reset link...</p>
        ) : success ? (
          <div className="space-y-3">
            <div className="rounded-sm border border-[#54B98B]/40 bg-[#54B98B]/10 px-3 py-2 text-[#54B98B]">
              {success}
            </div>
            <Link
              href="/login"
              className="inline-block rounded-sm border border-[#54B98B]/60 bg-[#54B98B]/15 px-3 py-1.5 font-mono text-xs text-[#54B98B]"
            >
              Sign In with New Password
            </Link>
          </div>
        ) : error ? (
          <Link
            href="/login"
            className="inline-block rounded-sm border border-[#F0A34A]/60 bg-[#F0A34A]/10 px-3 py-1.5 font-mono text-xs text-[#F0A34A]"
          >
            Request Another Reset Email
          </Link>
        ) : (
          <form onSubmit={(e) => void handleSubmit(e)} className="space-y-3">
            <div>
              <div className="flex items-center justify-between">
                <label className="block font-mono text-[10px] uppercase text-[#929BA5]">
                  New Password (8–20 characters)
                </label>
                <div className="flex items-center gap-3">
                  <span
                    className={`font-mono text-[10px] ${
                      newPassword.length === 0
                        ? "text-[#929BA5]"
                        : newPassword.length < 8 || newPassword.length > 20
                          ? "text-[#EF625C]"
                          : "text-[#54B98B]"
                    }`}
                  >
                    {newPassword.length}/20
                  </span>
                  <button
                    type="button"
                    onClick={() => setShowNew((v) => !v)}
                    className="font-mono text-[10px] text-[#929BA5] hover:text-[#E8ECEF]"
                  >
                    {showNew ? "Hide" : "Show"}
                  </button>
                </div>
              </div>
              <input
                type={showNew ? "text" : "password"}
                required
                value={newPassword}
                onChange={(e) => setNewPassword(e.target.value)}
                placeholder="8 to 20 characters (passphrases allowed)"
                className="mt-1 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-[#E8ECEF]"
              />
            </div>
            <div>
              <div className="flex items-center justify-between">
                <label className="block font-mono text-[10px] uppercase text-[#929BA5]">
                  Confirm New Password
                </label>
                <button
                  type="button"
                  onClick={() => setShowConfirm((v) => !v)}
                  className="font-mono text-[10px] text-[#929BA5] hover:text-[#E8ECEF]"
                >
                  {showConfirm ? "Hide" : "Show"}
                </button>
              </div>
              <input
                type={showConfirm ? "text" : "password"}
                required
                value={confirmPassword}
                onChange={(e) => setConfirmPassword(e.target.value)}
                className="mt-1 w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-2.5 py-1.5 font-mono text-[#E8ECEF]"
              />
              <p className="mt-1 text-[11px] text-[#929BA5]">
                8 to 20 characters. Passphrases are supported; no forced symbol rules.
              </p>
            </div>
            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-sm border border-[#54B98B]/60 bg-[#54B98B]/15 py-2 font-mono text-xs font-medium text-[#54B98B] disabled:opacity-50"
            >
              {busy ? "Updating..." : "Update Password"}
            </button>
          </form>
        )}
      </div>
    </div>
  );
}

export default function ResetPasswordPage() {
  return (
    <Suspense
      fallback={
        <div className="flex min-h-screen items-center justify-center font-mono text-xs text-[#929BA5]">
          Loading reset form...
        </div>
      }
    >
      <ResetPasswordInner />
    </Suspense>
  );
}
