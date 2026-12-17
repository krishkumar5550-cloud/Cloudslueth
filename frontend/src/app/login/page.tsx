"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState, type FormEvent } from "react";
import { useSimulation } from "@/components/SimulationProvider";
import {
  ApiClientError,
  forgotPassword,
  loginUser,
  registerUser,
  resendVerificationEmail,
} from "@/lib/api-client";

type AuthSection = "signin" | "newuser";

export default function LoginPage() {
  const router = useRouter();
  const { refreshShell } = useSimulation();

  const [section, setSection] = useState<AuthSection>("signin");
  const [forgotInline, setForgotInline] = useState(false);

  // Sign In state
  const [loginEmail, setLoginEmail] = useState("");
  const [loginPassword, setLoginPassword] = useState("");
  const [showLoginPassword, setShowLoginPassword] = useState(false);
  const [highlightForgot, setHighlightForgot] = useState(false);

  // Forgot Password inline state
  const [forgotEmail, setForgotEmail] = useState("");
  const [forgotResult, setForgotResult] = useState<{
    message: string;
    deliveryStatus: string;
    deliveryDetail: string;
    devUrl?: string | null;
  } | null>(null);

  // New User state
  const [regName, setRegName] = useState("");
  const [regEmail, setRegEmail] = useState("");
  const [regPassword, setRegPassword] = useState("");
  const [regConfirmPassword, setRegConfirmPassword] = useState("");
  const [regRole, setRegRole] = useState<"VIEWER" | "OPERATOR" | "ADMIN">("VIEWER");
  const [showRegPassword, setShowRegPassword] = useState(false);
  const [showRegConfirm, setShowRegConfirm] = useState(false);

  // Verification pending state
  const [pendingVerifyEmail, setPendingVerifyEmail] = useState<string | null>(null);
  const [verifyInfo, setVerifyInfo] = useState<{
    message: string;
    deliveryStatus: string;
    deliveryDetail: string;
    devUrl?: string | null;
    requestedRole?: string;
    roleRequestStatus?: string;
  } | null>(null);

  // Shared error / loading / resend state
  const [unverifiedLoginEmail, setUnverifiedLoginEmail] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [forgotResendSeconds, setForgotResendSeconds] = useState(0);

  useEffect(() => {
    if (forgotResendSeconds <= 0) return;
    const timer = window.setTimeout(() => {
      setForgotResendSeconds((seconds) => Math.max(0, seconds - 1));
    }, 1000);
    return () => window.clearTimeout(timer);
  }, [forgotResendSeconds]);

  const switchSection = (next: AuthSection) => {
    setSection(next);
    setForgotInline(false);
    setError(null);
    setFieldErrors({});
    setHighlightForgot(false);
    setUnverifiedLoginEmail(null);
  };

  const handleSignIn = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setError(null);
    setFieldErrors({});
    setHighlightForgot(false);
    setUnverifiedLoginEmail(null);

    if (!loginEmail.trim() || !loginPassword) {
      setError("Email address and password are required.");
      return;
    }

    setBusy(true);
    try {
      await loginUser({ email: loginEmail.trim(), password: loginPassword });
      await refreshShell();
      router.replace("/");
    } catch (err) {
      if (err instanceof ApiClientError) {
        if (err.statusCode === 401) {
          setError("Invalid email or password.");
          setHighlightForgot(true);
          setForgotEmail(loginEmail.trim());
        } else if (err.statusCode === 403) {
          setError(err.message);
          setUnverifiedLoginEmail(loginEmail.trim());
        } else {
          setError(err.message);
          if (err.fieldErrors) setFieldErrors(err.fieldErrors);
        }
      } else {
        setError("Unable to reach the authentication service. Please try again.");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleForgotSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setError(null);
    setForgotResult(null);

    const targetEmail = forgotEmail.trim();
    if (!targetEmail) {
      setError("Please enter your registered email address.");
      return;
    }

    setBusy(true);
    try {
      const res = await forgotPassword(targetEmail);
      setForgotResult({
        message: res.message,
        deliveryStatus: res.email_delivery_status,
        deliveryDetail: res.email_delivery_detail,
        devUrl: res.dev_action_url,
      });
      setForgotResendSeconds(60);
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? err.message
          : "Unable to process password reset request."
      );
    } finally {
      setBusy(false);
    }
  };

  const handleCreateAccount = async (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setError(null);
    setFieldErrors({});

    const nextFieldErrors: Record<string, string> = {};
    if (!regName.trim()) {
      nextFieldErrors.full_name = "Full name is required.";
    }
    if (!regEmail.trim()) {
      nextFieldErrors.email = "Email address is required.";
    }
    if (regPassword.length < 8 || regPassword.length > 20) {
      nextFieldErrors.password = "Password must be between 8 and 20 characters.";
    } else if (!regPassword.trim()) {
      nextFieldErrors.password = "Password cannot be blank.";
    }
    if (regConfirmPassword !== regPassword) {
      nextFieldErrors.confirm_password = "Passwords do not match.";
    }

    if (Object.keys(nextFieldErrors).length > 0) {
      setFieldErrors(nextFieldErrors);
      setError("Please correct the highlighted registration fields.");
      return;
    }

    setBusy(true);
    try {
      const profile = await registerUser({
        email: regEmail.trim(),
        full_name: regName.trim(),
        password: regPassword,
        confirm_password: regConfirmPassword,
        requested_role: regRole,
      });
      setPendingVerifyEmail(profile.email);
      setVerifyInfo({
        message:
          profile.email_delivery_status === "sent"
            ? `A verification link has been sent to ${profile.email}. Verify your email before signing in.`
            : `Account created for ${profile.email}, but email delivery is unavailable (${profile.email_delivery_detail ?? "SMTP not configured"}).`,
        deliveryStatus: profile.email_delivery_status ?? "unknown",
        deliveryDetail: profile.email_delivery_detail ?? "",
        devUrl: profile.dev_verification_url,
        requestedRole: profile.requested_role ?? regRole.toLowerCase(),
        roleRequestStatus: profile.role_request_status ?? "NOT_REQUIRED",
      });
    } catch (err) {
      if (err instanceof ApiClientError) {
        setError(err.message);
        if (err.fieldErrors) setFieldErrors(err.fieldErrors);
      } else {
        setError("Unable to reach the authentication service. Please try again.");
      }
    } finally {
      setBusy(false);
    }
  };

  const handleResendVerification = async (targetEmail: string) => {
    if (busy || !targetEmail) return;
    setBusy(true);
    setError(null);
    try {
      const res = await resendVerificationEmail(targetEmail);
      setVerifyInfo((prev) => ({
        message: res.message,
        deliveryStatus: res.email_delivery_status,
        deliveryDetail: res.email_delivery_detail,
        devUrl: res.dev_action_url,
        requestedRole: prev?.requestedRole,
        roleRequestStatus: prev?.roleRequestStatus,
      }));
    } catch (err) {
      setError(
        err instanceof ApiClientError
          ? err.message
          : "Unable to resend verification email."
      );
    } finally {
      setBusy(false);
    }
  };

  const pwLength = regPassword.length;
  const pwCounterTone =
    pwLength === 0
      ? "text-[#929BA5]"
      : pwLength < 8 || pwLength > 20
        ? "text-[#EF625C]"
        : "text-[#54B98B]";

  return (
    <div className="flex min-h-screen items-center justify-center bg-[#0B0D0F] px-4 py-10">
      <div className="w-full max-w-md rounded-sm border border-[#292F35] bg-[#111417] p-6">
        {/* Brand Header */}
        <div className="mb-5 flex items-center gap-3 border-b border-[#292F35] pb-4">
          <div className="flex h-8 w-8 items-center justify-center rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/10 font-mono text-xs font-bold text-[#54B98B]">
            CS
          </div>
          <div>
            <h1 className="text-base font-semibold text-[#E8ECEF]">CloudSleuth</h1>
            <p className="font-mono text-[10px] uppercase tracking-wider text-[#929BA5]">
              Infrastructure Intelligence &amp; Access Control
            </p>
          </div>
        </div>

        {/* Strictly Two Main Sections: SIGN IN | NEW USER */}
        <div
          role="tablist"
          aria-label="Authentication Sections"
          className="mb-5 grid grid-cols-2 gap-1 rounded-sm border border-[#292F35] bg-[#0B0D0F] p-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={section === "signin"}
            onClick={() => switchSection("signin")}
            className={`rounded-sm py-2 font-mono text-xs font-semibold uppercase tracking-wider transition ${
              section === "signin"
                ? "bg-[#171B1F] text-[#E8ECEF]"
                : "text-[#929BA5] hover:text-[#E8ECEF]"
            }`}
          >
            Sign In
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={section === "newuser"}
            onClick={() => switchSection("newuser")}
            className={`rounded-sm py-2 font-mono text-xs font-semibold uppercase tracking-wider transition ${
              section === "newuser"
                ? "bg-[#171B1F] text-[#E8ECEF]"
                : "text-[#929BA5] hover:text-[#E8ECEF]"
            }`}
          >
            New User
          </button>
        </div>

        {error && (
          <div
            role="alert"
            className="mb-4 rounded-sm border border-[#EF625C]/40 bg-[#EF625C]/10 px-3 py-2 text-xs text-[#EF625C]"
          >
            <div>{error}</div>
            {highlightForgot && section === "signin" && !forgotInline && (
              <button
                type="button"
                onClick={() => {
                  setForgotInline(true);
                  setError(null);
                  setForgotResult(null);
                  setForgotEmail(loginEmail.trim());
                }}
                className="mt-2 inline-block rounded-sm border border-[#F0A34A]/50 bg-[#F0A34A]/15 px-2.5 py-1 font-mono text-[11px] font-semibold text-[#F0A34A] hover:bg-[#F0A34A]/25"
              >
                Reset password via Forgot Password?
              </button>
            )}
            {unverifiedLoginEmail && section === "signin" && (
              <div className="mt-2">
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => handleResendVerification(unverifiedLoginEmail)}
                  className="rounded-sm border border-[#F0A34A]/40 bg-[#F0A34A]/15 px-2.5 py-1 font-mono text-[11px] font-semibold text-[#F0A34A] hover:bg-[#F0A34A]/25 disabled:opacity-50"
                >
                  Resend Verification Email
                </button>
              </div>
            )}
          </div>
        )}

        {/* Verification feedback banner when resent inside Sign In */}
        {section === "signin" && !forgotInline && verifyInfo && unverifiedLoginEmail && (
          <div className="mb-4 rounded-sm border border-[#54B98B]/40 bg-[#54B98B]/10 p-3 text-xs text-[#E8ECEF]">
            <p>{verifyInfo.message}</p>
            {verifyInfo.deliveryStatus !== "sent" && verifyInfo.deliveryDetail && (
              <p className="mt-1 font-mono text-[10px] text-[#F0A34A]">
                {verifyInfo.deliveryDetail}
              </p>
            )}
            {verifyInfo.devUrl && (
              <div className="mt-2 border-t border-[#292F35] pt-2">
                <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                  Development Verification Link
                </div>
                <Link
                  href={verifyInfo.devUrl.replace(/^https?:\/\/[^/]+/, "")}
                  className="mt-1 block break-all font-mono text-[11px] text-[#54B98B] underline"
                >
                  Open Verification Link
                </Link>
              </div>
            )}
          </div>
        )}

        {/* SECTION 1: SIGN IN (with inline Forgot Password flow) */}
        {section === "signin" && !forgotInline && (
          <form onSubmit={handleSignIn} className="space-y-4">
            <div>
              <label
                htmlFor="signin-email"
                className="mb-1 block font-mono text-[11px] uppercase tracking-wider text-[#929BA5]"
              >
                Email Address
              </label>
              <input
                id="signin-email"
                type="email"
                required
                autoComplete="email"
                value={loginEmail}
                onChange={(e) => setLoginEmail(e.target.value)}
                placeholder="engineer@cloudsleuth.local"
                className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-3 py-2 text-xs text-[#E8ECEF] placeholder-[#929BA5]/50 focus:border-[#54B98B] focus:outline-none"
              />
              {fieldErrors.email && (
                <p className="mt-1 text-[11px] text-[#EF625C]">{fieldErrors.email}</p>
              )}
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between">
                <label
                  htmlFor="signin-password"
                  className="block font-mono text-[11px] uppercase tracking-wider text-[#929BA5]"
                >
                  Password
                </label>
                <button
                  type="button"
                  onClick={() => setShowLoginPassword((prev) => !prev)}
                  className="font-mono text-[11px] text-[#929BA5] hover:text-[#E8ECEF]"
                >
                  {showLoginPassword ? "Hide" : "Show"}
                </button>
              </div>
              <input
                id="signin-password"
                type={showLoginPassword ? "text" : "password"}
                required
                autoComplete="current-password"
                value={loginPassword}
                onChange={(e) => setLoginPassword(e.target.value)}
                placeholder="Enter your password"
                className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-3 py-2 text-xs text-[#E8ECEF] placeholder-[#929BA5]/50 focus:border-[#54B98B] focus:outline-none"
              />
              {fieldErrors.password && (
                <p className="mt-1 text-[11px] text-[#EF625C]">{fieldErrors.password}</p>
              )}
            </div>

            <div className="flex items-center justify-between pt-1">
              <button
                type="button"
                onClick={() => {
                  setForgotInline(true);
                  setError(null);
                  setForgotResult(null);
                  setForgotEmail(loginEmail.trim());
                }}
                className={`font-mono text-xs transition ${
                  highlightForgot
                    ? "font-semibold text-[#F0A34A] underline"
                    : "text-[#929BA5] hover:text-[#E8ECEF]"
                }`}
              >
                Forgot Password?
              </button>
            </div>

            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/15 py-2 font-mono text-xs font-semibold text-[#54B98B] transition hover:bg-[#54B98B]/25 disabled:opacity-50"
            >
              {busy ? "Signing In..." : "Sign In"}
            </button>
          </form>
        )}

        {/* INLINE FORGOT PASSWORD INSIDE SIGN IN */}
        {section === "signin" && forgotInline && (
          <div className="space-y-4">
            <div className="border-b border-[#292F35] pb-2">
              <h2 className="text-sm font-semibold text-[#E8ECEF]">Password Recovery</h2>
              <p className="mt-0.5 text-xs text-[#929BA5]">
                Enter your registered email address to receive a single-use reset link.
              </p>
            </div>

            <form onSubmit={handleForgotSubmit} className="space-y-4">
              <div>
                <label
                  htmlFor="forgot-email"
                  className="mb-1 block font-mono text-[11px] uppercase tracking-wider text-[#929BA5]"
                >
                  Registered Email Address
                </label>
                <input
                  id="forgot-email"
                  type="email"
                  required
                  autoComplete="email"
                  value={forgotEmail}
                  onChange={(e) => setForgotEmail(e.target.value)}
                  placeholder="engineer@cloudsleuth.local"
                  className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-3 py-2 text-xs text-[#E8ECEF] placeholder-[#929BA5]/50 focus:border-[#54B98B] focus:outline-none"
                />
              </div>

              <button
                type="submit"
                disabled={busy}
                className="w-full rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/15 py-2 font-mono text-xs font-semibold text-[#54B98B] transition hover:bg-[#54B98B]/25 disabled:opacity-50"
              >
                {busy ? "Sending Reset Link..." : "Send Reset Link"}
              </button>
            </form>

            {forgotResult && (
              <div className="rounded-sm border border-[#54B98B]/40 bg-[#54B98B]/10 p-3 text-xs text-[#E8ECEF]">
                <p>{forgotResult.message}</p>
                {forgotResult.deliveryStatus !== "sent" && forgotResult.deliveryDetail && (
                  <p className="mt-1 font-mono text-[10px] text-[#F0A34A]">
                    Email delivery notice: {forgotResult.deliveryDetail}
                  </p>
                )}
                    {forgotResult && forgotResendSeconds === 0 && (
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleForgotSubmit({ preventDefault: () => undefined } as FormEvent)}
                    className="mt-2 rounded-sm border border-[#292F35] px-2.5 py-1.5 font-mono text-[10px] text-[#929BA5] hover:text-[#E8ECEF] disabled:opacity-50"
                  >
                    Resend Reset Email
                  </button>
                )}
                {forgotResendSeconds > 0 && (
                  <p className="mt-2 font-mono text-[10px] text-[#929BA5]">
                    Resend available in {forgotResendSeconds}s
                  </p>
                )}
            {forgotResult.devUrl && (
                  <div className="mt-2 border-t border-[#292F35] pt-2">
                    <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                      Development Reset Link (SMTP Unconfigured)
                    </div>
                    <Link
                      href={forgotResult.devUrl.replace(/^https?:\/\/[^/]+/, "")}
                      className="mt-1 block break-all font-mono text-[11px] text-[#54B98B] underline"
                    >
                      Open Password Reset Page
                    </Link>
                  </div>
                )}
              </div>
            )}

            <button
              type="button"
              onClick={() => {
                setForgotInline(false);
                setError(null);
                setForgotResult(null);
              }}
              className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] py-2 font-mono text-xs text-[#929BA5] hover:text-[#E8ECEF]"
            >
              Back to Sign In
            </button>
          </div>
        )}

        {/* SECTION 2: NEW USER */}
        {section === "newuser" && !pendingVerifyEmail && (
          <form onSubmit={handleCreateAccount} className="space-y-3.5">
            <div>
              <label
                htmlFor="reg-name"
                className="mb-1 block font-mono text-[11px] uppercase tracking-wider text-[#929BA5]"
              >
                Full Name
              </label>
              <input
                id="reg-name"
                type="text"
                required
                value={regName}
                onChange={(e) => setRegName(e.target.value)}
                placeholder="Alex Morgan"
                className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-3 py-2 text-xs text-[#E8ECEF] placeholder-[#929BA5]/50 focus:border-[#54B98B] focus:outline-none"
              />
              {fieldErrors.full_name && (
                <p className="mt-1 text-[11px] text-[#EF625C]">{fieldErrors.full_name}</p>
              )}
            </div>

            <div>
              <label
                htmlFor="reg-email"
                className="mb-1 block font-mono text-[11px] uppercase tracking-wider text-[#929BA5]"
              >
                Email Address
              </label>
              <input
                id="reg-email"
                type="email"
                required
                autoComplete="email"
                value={regEmail}
                onChange={(e) => setRegEmail(e.target.value)}
                placeholder="engineer@cloudsleuth.local"
                className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-3 py-2 text-xs text-[#E8ECEF] placeholder-[#929BA5]/50 focus:border-[#54B98B] focus:outline-none"
              />
              {fieldErrors.email && (
                <p className="mt-1 text-[11px] text-[#EF625C]">{fieldErrors.email}</p>
              )}
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between">
                <label
                  htmlFor="reg-password"
                  className="block font-mono text-[11px] uppercase tracking-wider text-[#929BA5]"
                >
                  Password (8–20 characters)
                </label>
                <div className="flex items-center gap-3">
                  <span className={`font-mono text-[11px] ${pwCounterTone}`}>
                    {pwLength}/20
                  </span>
                  <button
                    type="button"
                    onClick={() => setShowRegPassword((prev) => !prev)}
                    className="font-mono text-[11px] text-[#929BA5] hover:text-[#E8ECEF]"
                  >
                    {showRegPassword ? "Hide" : "Show"}
                  </button>
                </div>
              </div>
              <input
                id="reg-password"
                type={showRegPassword ? "text" : "password"}
                required
                autoComplete="new-password"
                value={regPassword}
                onChange={(e) => setRegPassword(e.target.value)}
                placeholder="8 to 20 characters (passphrases allowed)"
                className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-3 py-2 text-xs text-[#E8ECEF] placeholder-[#929BA5]/50 focus:border-[#54B98B] focus:outline-none"
              />
              {fieldErrors.password && (
                <p className="mt-1 text-[11px] text-[#EF625C]">{fieldErrors.password}</p>
              )}
            </div>

            <div>
              <div className="mb-1 flex items-center justify-between">
                <label
                  htmlFor="reg-confirm-password"
                  className="block font-mono text-[11px] uppercase tracking-wider text-[#929BA5]"
                >
                  Confirm Password
                </label>
                <button
                  type="button"
                  onClick={() => setShowRegConfirm((prev) => !prev)}
                  className="font-mono text-[11px] text-[#929BA5] hover:text-[#E8ECEF]"
                >
                  {showRegConfirm ? "Hide" : "Show"}
                </button>
              </div>
              <input
                id="reg-confirm-password"
                type={showRegConfirm ? "text" : "password"}
                required
                autoComplete="new-password"
                value={regConfirmPassword}
                onChange={(e) => setRegConfirmPassword(e.target.value)}
                placeholder="Re-enter password"
                className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-3 py-2 text-xs text-[#E8ECEF] placeholder-[#929BA5]/50 focus:border-[#54B98B] focus:outline-none"
              />
              {fieldErrors.confirm_password && (
                <p className="mt-1 text-[11px] text-[#EF625C]">{fieldErrors.confirm_password}</p>
              )}
            </div>

            <div>
              <label
                htmlFor="reg-role"
                className="mb-1 block font-mono text-[11px] uppercase tracking-wider text-[#929BA5]"
              >
                Requested Role
              </label>
              <select
                id="reg-role"
                value={regRole}
                onChange={(e) => setRegRole(e.target.value as "VIEWER" | "OPERATOR" | "ADMIN")}
                className="w-full rounded-sm border border-[#292F35] bg-[#0B0D0F] px-3 py-2 font-mono text-xs text-[#E8ECEF] focus:border-[#54B98B] focus:outline-none"
              >
                <option value="VIEWER">VIEWER (Standard Read-Only Access)</option>
                <option value="OPERATOR">OPERATOR (Requires Admin Approval)</option>
                <option value="ADMIN">ADMIN (Requires Admin Approval)</option>
              </select>
              <p className="mt-1 text-[11px] text-[#929BA5]">
                All new accounts start with VIEWER permissions. Elevated requests remain pending until approved by an Admin.
              </p>
            </div>

            <button
              type="submit"
              disabled={busy}
              className="w-full rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/15 py-2 font-mono text-xs font-semibold text-[#54B98B] transition hover:bg-[#54B98B]/25 disabled:opacity-50"
            >
              {busy ? "Creating Account..." : "Create Account"}
            </button>
          </form>
        )}

        {/* VERIFICATION PENDING SCREEN AFTER REGISTRATION */}
        {section === "newuser" && pendingVerifyEmail && verifyInfo && (
          <div className="space-y-4">
            <div className="rounded-sm border border-[#54B98B]/40 bg-[#54B98B]/10 p-4 text-xs text-[#E8ECEF]">
              <h2 className="font-mono text-xs font-semibold uppercase tracking-wider text-[#54B98B]">
                Email Verification Pending
              </h2>
              <p className="mt-2">{verifyInfo.message}</p>
              {verifyInfo.requestedRole && verifyInfo.requestedRole !== "viewer" && (
                <p className="mt-2 font-mono text-[11px] text-[#929BA5]">
                  Assigned Role: <span className="text-[#E8ECEF]">VIEWER</span> · Requested Role:{" "}
                  <span className="text-[#F0A34A]">{verifyInfo.requestedRole.toUpperCase()}</span> (
                  {verifyInfo.roleRequestStatus})
                </p>
              )}
              {verifyInfo.deliveryStatus !== "sent" && verifyInfo.deliveryDetail && (
                <p className="mt-2 font-mono text-[10px] text-[#F0A34A]">
                  {verifyInfo.deliveryDetail}
                </p>
              )}
              {verifyInfo.devUrl && (
                <div className="mt-3 border-t border-[#292F35] pt-2">
                  <div className="font-mono text-[10px] uppercase text-[#929BA5]">
                    Development Verification Link (SMTP Unconfigured)
                  </div>
                  <Link
                    href={verifyInfo.devUrl.replace(/^https?:\/\/[^/]+/, "")}
                    className="mt-1 block break-all font-mono text-[11px] text-[#54B98B] underline"
                  >
                    Verify Email Address
                  </Link>
                </div>
              )}
            </div>

            <div className="flex gap-2">
              <button
                type="button"
                disabled={busy}
                onClick={() => handleResendVerification(pendingVerifyEmail)}
                className="flex-1 rounded-sm border border-[#292F35] bg-[#171B1F] py-2 font-mono text-xs text-[#E8ECEF] hover:border-[#54B98B]/40 disabled:opacity-50"
              >
                {busy ? "Sending..." : "Resend Verification"}
              </button>
              <button
                type="button"
                onClick={() => {
                  setPendingVerifyEmail(null);
                  setVerifyInfo(null);
                  switchSection("signin");
                  setLoginEmail(pendingVerifyEmail);
                }}
                className="flex-1 rounded-sm border border-[#54B98B]/50 bg-[#54B98B]/15 py-2 font-mono text-xs font-semibold text-[#54B98B] hover:bg-[#54B98B]/25"
              >
                Go to Sign In
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
