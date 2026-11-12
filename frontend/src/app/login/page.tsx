"use client";

import { useState, useEffect } from "react";
import { useRouter } from "next/navigation";
import { api, ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { BrandMark } from "@/components/fp/brand-mark";
import { Loader2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { InputOTP, InputOTPGroup, InputOTPSeparator, InputOTPSlot } from "@/components/ui/input-otp";

export default function LoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [step, setStep] = useState<"password" | "totp">("password");
  const [code, setCode] = useState("");
  const [useRecovery, setUseRecovery] = useState(false);
  const { login, verifyTotp } = useAuth();
  const router = useRouter();

  // Only same-site relative paths; anything else goes to the dashboard.
  const goNext = () => {
    const next = new URLSearchParams(window.location.search).get("next") || "/";
    // Only ever navigate within this site: resolve against our own origin and
    // refuse anything that lands elsewhere or carries control characters.
    let target = "/";
    if (!/[\u0000-\u001f\\]/.test(next)) {
      try {
        const url = new URL(next, window.location.origin);
        if (url.origin === window.location.origin) {
          // A path such as "/.//host" normalises to "//host", which a router
          // would treat as another site: collapse leading slashes to one.
          target = "/" + (url.pathname + url.search).replace(/^\/+/, "");
        }
      } catch {
        target = "/";
      }
    }
    router.push(target);
  };

  // The session cookie is SameSite=Strict, so a first navigation from another
  // site arrives without it and lands here; the same-origin call below does
  // carry it. Already signed in: continue to the page that was asked for.
  useEffect(() => {
    api.me().then(goNext).catch(() => {});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const failureMessage = (err: unknown, generic: string) => {
    if (err instanceof ApiError && err.status === 429) {
      const mins = err.retryAfter ? Math.max(1, Math.ceil(err.retryAfter / 60)) : null;
      return mins
        ? `Too many attempts. Try again in about ${mins} ${mins === 1 ? "minute" : "minutes"}.`
        : "Too many attempts. Please wait a few minutes and try again.";
    }
    // Wrong password, unknown user and a locked account all look the same.
    return generic;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      if (step === "password") {
        const result = await login(email, password);
        if (result === "totp_required") {
          setPassword("");
          setStep("totp");
        } else {
          goNext();
        }
      } else {
        const value = code.trim();
        await verifyTotp(useRecovery ? { recovery_code: value } : { code: value });
        goNext();
      }
    } catch (err) {
      if (err instanceof TypeError) {
        setError("The server could not be reached. Check your connection.");
      } else {
        setError(
          failureMessage(
            err,
            step === "password" ? "Sign in failed. Check your email and password." : "That code was not accepted.",
          ),
        );
      }
      if (step === "totp") setCode("");
    } finally {
      setLoading(false);
    }
  };

  const codeReady = useRecovery ? code.trim().length > 0 : code.length === 6;

  return (
    <div className="flex min-h-dvh w-full items-center justify-center px-4 py-10">
      <div className="surface glass-strong w-full max-w-[400px] rounded-[22px] p-6 sm:p-7">
        <div className="mb-5 flex items-center gap-2.5">
          <BrandMark size={36} className="rounded-[10px]" />
          <span translate="no" className="text-[15px] font-bold">FinPilot</span>
        </div>
        <h1 className="type-title">{step === "password" ? "Sign in" : "Enter your code"}</h1>
        <p className="mt-1.5 mb-5 text-[13px] text-muted-foreground">
          {step === "password"
            ? "Your data stays on your own server."
            : useRecovery
              ? "Type one of your recovery codes. Each works once."
              : "Open your authenticator app and type the 6-digit code for FinPilot."}
        </p>

        <form onSubmit={handleSubmit} className="flex flex-col gap-4" noValidate={false}>
          {step === "password" ? (
            <>
              <div className="flex flex-col gap-1.5">
                <label htmlFor="login-email" className="text-[13px] font-semibold">Email</label>
                <Input
                  id="login-email"
                  type="email"
                  autoComplete="username"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  placeholder="you@example.com"
                  className="h-12 md:h-11"
                  aria-invalid={error ? true : undefined}
                  required
                />
              </div>
              <div className="flex flex-col gap-1.5">
                <label htmlFor="login-password" className="text-[13px] font-semibold">Password</label>
                <Input
                  id="login-password"
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="h-12 md:h-11"
                  aria-invalid={error ? true : undefined}
                  aria-describedby={error ? "login-error" : undefined}
                  required
                />
                {error && <p id="login-error" role="alert" className="text-[13px] font-medium text-loss">{error}</p>}
              </div>
            </>
          ) : (
            <div className="flex flex-col gap-2">
              {useRecovery ? (
                <>
                  <label htmlFor="login-recovery" className="text-[13px] font-semibold">Recovery code</label>
                  <Input
                    id="login-recovery"
                    autoFocus
                    autoComplete="off"
                    autoCapitalize="none"
                    spellCheck={false}
                    value={code}
                    onChange={(e) => setCode(e.target.value)}
                    placeholder="XXXX-XXXX-XXXX-XXXX"
                    className="h-12 font-mono md:h-11"
                    aria-invalid={error ? true : undefined}
                    aria-describedby={error ? "login-error" : undefined}
                    required
                  />
                </>
              ) : (
                <>
                  <label htmlFor="login-code" className="sr-only">6-digit authentication code</label>
                  <InputOTP
                    id="login-code"
                    maxLength={6}
                    value={code}
                    onChange={(v) => setCode(v.replace(/\D/g, ""))}
                    pattern="[0-9]*"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    autoFocus
                    aria-invalid={error ? true : undefined}
                    aria-describedby={error ? "login-error" : undefined}
                    containerClassName="justify-center"
                  >
                    <InputOTPGroup>
                      <InputOTPSlot index={0} /><InputOTPSlot index={1} /><InputOTPSlot index={2} />
                    </InputOTPGroup>
                    <InputOTPSeparator />
                    <InputOTPGroup>
                      <InputOTPSlot index={3} /><InputOTPSlot index={4} /><InputOTPSlot index={5} />
                    </InputOTPGroup>
                  </InputOTP>
                </>
              )}
              {error && <p id="login-error" role="alert" className="text-center text-[13px] font-medium text-loss">{error}</p>}
            </div>
          )}

          <Button type="submit" size="lg" disabled={loading || (step === "totp" && !codeReady)} className="h-12 w-full md:h-11">
            {loading && <Loader2 className="animate-spin" aria-hidden="true" />}
            {loading ? "Signing in…" : step === "password" ? "Sign in" : "Verify"}
          </Button>

          {step === "totp" && (
            <div className="flex flex-col items-center gap-1">
              <button
                type="button"
                className="min-h-11 px-2 text-[13px] font-semibold text-accent-foreground underline-offset-4 hover:underline"
                onClick={() => { setUseRecovery(!useRecovery); setCode(""); setError(""); }}
              >
                {useRecovery ? "Use an authentication code instead" : "Use a recovery code instead"}
              </button>
              <button
                type="button"
                className="min-h-11 px-2 text-[13px] text-muted-foreground underline-offset-4 hover:underline"
                onClick={() => { setStep("password"); setCode(""); setUseRecovery(false); setError(""); }}
              >
                Back to password
              </button>
            </div>
          )}
        </form>
      </div>
    </div>
  );
}
