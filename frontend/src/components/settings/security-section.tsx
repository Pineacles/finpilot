"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Download, KeyRound, Laptop, Lock, ShieldCheck, Smartphone } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";
import { IconChip } from "@/components/fp/card-heading";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Field, SettingsCard } from "@/components/settings/fields";
import { api, ApiError, type TotpSetup } from "@/lib/api";
import { useAuth, ME_KEY } from "@/lib/auth";
import { listDate, time } from "@/lib/format";
import { deviceName, MISMATCH, otherSessions, passwordProblem, recoveryCodesText } from "@/lib/settings-logic";
import { settingsApi } from "@/lib/settings-api";
import { settingsKeys, useRevokeSession, useSessionsQuery } from "@/hooks/use-settings-data";

function message(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.status === 429) return "Too many attempts. Wait a few minutes.";
  if (err instanceof ApiError && err.status === 401) return "Password or code not accepted.";
  return err instanceof ApiError ? err.message : fallback;
}

// The QR code is drawn in the browser from the otpauth URI; the secret never leaves this page.
function Qr({ uri }: { uri: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    let live = true;
    // The QR encoder is only needed while enrolling two-factor, so it loads then, not with Settings.
    import("qrcode").then((QRCode) => QRCode.toDataURL(uri, { margin: 1, width: 176 })).then((d) => { if (live) setSrc(d); }).catch(() => {});
    return () => { live = false; };
  }, [uri]);
  // eslint-disable-next-line @next/next/no-img-element
  return src ? <img src={src} alt="QR code for your authenticator app" width={176} height={176} className="rounded-lg bg-white p-1" /> : <Skeleton className="size-44" />;
}

/** Recovery codes, shown once. Copy and download are the only ways to keep them: the server stores
 *  hashes and cannot show them again. */
function RecoveryCodesPanel({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  const text = recoveryCodesText(codes);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(codes.join("\n"));
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      toast.add({ title: "Could not copy", description: "Select the codes and copy them by hand.", type: "error" });
    }
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    const a = document.createElement("a");
    a.href = url;
    a.download = "finpilot-recovery-codes.txt";
    a.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return (
    <div role="status" className="flex flex-col gap-2.5 rounded-lg bg-warning/12 px-3.5 py-3">
      <p className="text-[13px] font-[600] text-warning">Recovery codes. Keep them somewhere safe: each works once, and they are not shown again.</p>
      <ul className="grid grid-cols-2 gap-1 font-mono text-[13px] select-all">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
      <div className="flex flex-wrap gap-2">
        <Button size="sm" variant="outline" className="h-11 md:h-8" onClick={() => void copy()}>
          {copied ? <Check data-icon="inline-start" aria-hidden="true" /> : <Copy data-icon="inline-start" aria-hidden="true" />}
          {copied ? "Copied" : "Copy"}
        </Button>
        <Button size="sm" variant="outline" className="h-11 md:h-8" onClick={download}>
          <Download data-icon="inline-start" aria-hidden="true" />Download .txt
        </Button>
        <Button size="sm" className="h-11 md:h-8" onClick={onDone}>I have saved them</Button>
      </div>
    </div>
  );
}

function TwoStepCard() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const enabled = !!user?.totp_enabled;
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [mode, setMode] = useState<"idle" | "enable" | "disable" | "codes">("idle");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const run = async (fn: () => Promise<void>, fallback: string) => {
    setError(""); setBusy(true);
    try { await fn(); } catch (err) { setError(message(err, fallback)); } finally { setBusy(false); }
  };
  const reset = () => { setMode("idle"); setSetup(null); setPassword(""); setCode(""); setError(""); };

  const start = () => run(async () => { setSetup(await api.totpSetup(password)); setPassword(""); }, "Could not start the setup.");
  const confirm = () => run(async () => {
    const r = await api.totpEnable(code.trim());
    setCodes(r.recovery_codes);
    reset();
    await qc.invalidateQueries({ queryKey: ME_KEY });
  }, "Could not turn on two-step sign-in.");
  const disable = () => run(async () => {
    await api.totpDisable(password, code.trim());
    reset();
    toast.add({ title: "Two-step sign-in is off", type: "success", timeout: 3000 });
    await qc.invalidateQueries({ queryKey: ME_KEY });
  }, "Could not turn off two-step sign-in.");

  const regenerate = () => run(async () => {
    const r = await settingsApi.newRecoveryCodes(password, code.trim());
    setCodes(r.recovery_codes);
    reset();
  }, "Could not create new recovery codes.");

  return (
    <SettingsCard
      id="security"
      icon={Lock}
      title="Two-step sign-in"
      description={enabled ? "You enter a 6-digit code from your authenticator app after your password." : "Add a code from an authenticator app to your sign-in."}
      action={<Badge variant={enabled ? "ok" : "secondary"}>{enabled ? "On" : "Off"}</Badge>}
    >
      {codes && <RecoveryCodesPanel codes={codes} onDone={() => setCodes(null)} />}

      {!enabled && mode === "idle" && <div><Button onClick={() => setMode("enable")}>Turn on</Button></div>}
      {enabled && mode === "idle" && (
        <div className="flex flex-wrap gap-2">
          <Button variant="outline" onClick={() => { setCodes(null); setMode("codes"); }}>New recovery codes</Button>
          <Button variant="destructive" onClick={() => setMode("disable")}>Turn off</Button>
        </div>
      )}

      {mode === "enable" && !setup && (
        <form onSubmit={(e) => { e.preventDefault(); void start(); }} className="flex max-w-sm flex-col gap-3">
          <Field label="Your password">{(p) => <Input {...p} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />}</Field>
          <div className="flex gap-2">
            <Button type="submit" disabled={busy || !password}>Continue</Button>
            <Button type="button" variant="outline" onClick={reset}>Cancel</Button>
          </div>
        </form>
      )}
      {mode === "enable" && setup && (
        <form onSubmit={(e) => { e.preventDefault(); void confirm(); }} className="flex max-w-sm flex-col gap-3">
          <p className="text-[13px]">Scan the code with an authenticator app, or type the secret in by hand, then confirm with a code.</p>
          <Qr uri={setup.otpauth_uri} />
          <code className="break-all font-mono text-[13px] select-all">{setup.secret}</code>
          <Field label="6-digit code">{(p) => <Input {...p} inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />}</Field>
          <div className="flex gap-2">
            <Button type="submit" disabled={busy || !code.trim()}>Confirm</Button>
            <Button type="button" variant="outline" onClick={reset}>Cancel</Button>
          </div>
        </form>
      )}
      {mode === "codes" && (
        <form onSubmit={(e) => { e.preventDefault(); void regenerate(); }} className="flex max-w-sm flex-col gap-3">
          <p className="text-[13px]">Your current recovery codes stop working at once. Confirm with your password and a code from the app.</p>
          <Field label="Your password">{(p) => <Input {...p} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />}</Field>
          <Field label="6-digit code">{(p) => <Input {...p} inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />}</Field>
          <div className="flex gap-2">
            <Button type="submit" disabled={busy || !password || !code.trim()}>Create new codes</Button>
            <Button type="button" variant="outline" onClick={reset}>Cancel</Button>
          </div>
        </form>
      )}
      {mode === "disable" && (
        <form onSubmit={(e) => { e.preventDefault(); void disable(); }} className="flex max-w-sm flex-col gap-3">
          <Field label="Your password">{(p) => <Input {...p} type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />}</Field>
          <Field label="6-digit code">{(p) => <Input {...p} inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />}</Field>
          <div className="flex gap-2">
            <Button type="submit" variant="destructive" disabled={busy || !password || !code.trim()}>Turn off</Button>
            <Button type="button" variant="outline" onClick={reset}>Cancel</Button>
          </div>
        </form>
      )}
      {error && <p role="alert" className="text-[13px] text-loss">{error}</p>}
    </SettingsCard>
  );
}

function PasswordCard() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const totp = !!user?.totp_enabled;
  const [current, setCurrent] = useState("");
  const [code, setCode] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [touched, setTouched] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const problem = next ? passwordProblem({ email: user?.email ?? "", current, next, confirm }) : null;
  const mismatch = problem === MISMATCH;
  const newError = problem && !mismatch ? problem : null;
  const confirmError = mismatch && (confirm.length > 0 || touched) ? problem : null;
  const ready = !!current && !!next && !!confirm && !problem && (!totp || !!code.trim());

  const submit = async () => {
    setTouched(true); setError("");
    if (!ready) return;
    setBusy(true);
    try {
      await settingsApi.changePassword(current, next, totp ? code.trim() : undefined);
      setCurrent(""); setCode(""); setNext(""); setConfirm(""); setTouched(false);
      toast.add({ title: "Password changed", description: "Your other devices were signed out.", type: "success", timeout: 5000 });
      await qc.invalidateQueries({ queryKey: settingsKeys.sessions() });
    } catch (err) {
      setError(message(err, "Could not change the password."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <SettingsCard
      id="password"
      icon={KeyRound}
      title="Password"
      description="Changing it signs out your other devices. This one stays signed in."
    >
      <form onSubmit={(e) => { e.preventDefault(); void submit(); }} className="flex max-w-sm flex-col gap-3">
        {/* Password managers want the account name next to a password field. Hidden from the page and from assistive tech. */}
        <input type="text" name="username" autoComplete="username" value={user?.email ?? ""} readOnly hidden tabIndex={-1} aria-hidden="true" />
        <Field label="Current password">{(p) => <Input {...p} type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />}</Field>
        {totp && <Field label="6-digit code">{(p) => <Input {...p} inputMode="numeric" autoComplete="one-time-code" value={code} onChange={(e) => setCode(e.target.value)} />}</Field>}
        <Field label="New password" hint="At least 12 characters." error={newError}>
          {(p) => <Input {...p} type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />}
        </Field>
        <Field label="New password again" error={confirmError}>
          {(p) => <Input {...p} type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />}
        </Field>
        {error && <p role="alert" className="text-[13px] text-loss">{error}</p>}
        <div><Button type="submit" disabled={busy || !current || !next || !confirm}>Change password</Button></div>
      </form>
    </SettingsCard>
  );
}

function DevicesCard() {
  const sessions = useSessionsQuery();
  const revoke = useRevokeSession();
  const qc = useQueryClient();
  const router = useRouter();
  const [confirmAll, setConfirmAll] = useState(false);
  const [alsoKeys, setAlsoKeys] = useState(false);
  const list = sessions.data ?? [];
  const others = otherSessions(list);

  const signOutOthers = async () => {
    try {
      await Promise.all(others.map((s) => revoke.mutateAsync(s.id)));
      toast.add({ title: "Other devices signed out", type: "success", timeout: 3000 });
    } catch {
      toast.add({ title: "Could not sign out every device", type: "error" });
    }
  };

  const signOutEverywhere = async () => {
    setConfirmAll(false);
    try {
      await api.logoutAll(alsoKeys);
      qc.clear();
      router.push("/login");
    } catch {
      toast.add({ title: "Could not sign out", type: "error" });
    }
  };

  return (
    <SettingsCard
      id="devices"
      icon={ShieldCheck}
      title="Signed-in devices"
      action={
        <div className="flex gap-2">
          {others.length > 0 && <Button variant="outline" size="sm" disabled={revoke.isPending} onClick={() => void signOutOthers()}>Sign out others</Button>}
          <Button variant="outline" size="sm" onClick={() => setConfirmAll(true)}>Sign out everywhere</Button>
        </div>
      }
    >
      {sessions.isError ? (
        <ErrorState title="Devices could not be loaded" message="Reload the page to try again." onRetry={() => void sessions.refetch()} />
      ) : sessions.isPending ? (
        <LoadingBlock><Skeleton className="h-28" /></LoadingBlock>
      ) : (
        <ul className="flex flex-col divide-y divide-border">
          {list.map((s) => {
            const phone = /Android|iPhone|iPad/i.test(s.user_agent ?? "");
            return (
              <li key={s.id} className="flex items-center gap-3 py-2.5 first:pt-0 last:pb-0">
                <IconChip icon={phone ? Smartphone : Laptop} className="size-10 rounded-[11px]" />
                <div className="min-w-0 flex-1">
                  <p className="flex items-center gap-2 text-[14px] font-[600]">
                    <span className="truncate">{deviceName(s.user_agent)}</span>
                    {s.current && <Badge variant="transfer">This device</Badge>}
                  </p>
                  <p className="truncate type-meta text-muted-foreground">Last active {listDate(s.last_seen_at)} {time(s.last_seen_at)}{s.ip ? `, ${s.ip}` : ""}</p>
                </div>
                {!s.current && (
                  <Button variant="outline" size="sm" className="h-11 md:h-8" disabled={revoke.isPending} aria-label={`Sign out ${deviceName(s.user_agent)}`} onClick={() => revoke.mutate(s.id)}>Sign out</Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      <AlertDialog open={confirmAll} onOpenChange={setConfirmAll}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Sign out everywhere?</AlertDialogTitle>
            <AlertDialogDescription>Every device, including this one, has to sign in again.</AlertDialogDescription>
          </AlertDialogHeader>
          <label className="flex items-center gap-2 text-[13px]">
            <input type="checkbox" checked={alsoKeys} onChange={(e) => setAlsoKeys(e.target.checked)} className="size-4 accent-[var(--primary)]" />
            Also revoke every agent key
          </label>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => void signOutEverywhere()}>Sign out everywhere</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsCard>
  );
}

export function SecuritySection() {
  return (
    <>
      <TwoStepCard />
      <PasswordCard />
      <DevicesCard />
    </>
  );
}
