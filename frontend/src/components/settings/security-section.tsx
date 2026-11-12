"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import QRCode from "qrcode";
import { Laptop, Lock, ShieldCheck, Smartphone } from "lucide-react";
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
import { deviceName, otherSessions } from "@/lib/settings-logic";
import { useRevokeSession, useSessionsQuery } from "@/hooks/use-settings-data";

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
    QRCode.toDataURL(uri, { margin: 1, width: 176 }).then((d) => { if (live) setSrc(d); }).catch(() => {});
    return () => { live = false; };
  }, [uri]);
  // eslint-disable-next-line @next/next/no-img-element
  return src ? <img src={src} alt="QR code for your authenticator app" width={176} height={176} className="rounded-lg bg-white p-1" /> : <Skeleton className="size-44" />;
}

function TwoStepCard() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const enabled = !!user?.totp_enabled;
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [mode, setMode] = useState<"idle" | "enable" | "disable">("idle");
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

  return (
    <SettingsCard
      id="security"
      icon={Lock}
      title="Two-step sign-in"
      description={enabled ? "You enter a 6-digit code from your authenticator app after your password." : "Add a code from an authenticator app to your sign-in."}
      action={<Badge variant={enabled ? "ok" : "secondary"}>{enabled ? "On" : "Off"}</Badge>}
    >
      {codes && (
        <div role="status" className="flex flex-col gap-2.5 rounded-lg bg-warning/12 px-3.5 py-3">
          <p className="text-[13px] font-[600] text-warning">Recovery codes. Keep them somewhere safe: each works once, and they are not shown again.</p>
          <ul className="grid grid-cols-2 gap-1 font-mono text-[13px] select-all">{codes.map((c) => <li key={c}>{c}</li>)}</ul>
          <div><Button size="sm" onClick={() => setCodes(null)}>I have saved them</Button></div>
        </div>
      )}

      {!enabled && mode === "idle" && <div><Button onClick={() => setMode("enable")}>Turn on</Button></div>}
      {enabled && mode === "idle" && <div><Button variant="destructive" onClick={() => setMode("disable")}>Turn off</Button></div>}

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
      <p className="type-meta text-muted-foreground">To change your password, an operator runs <code className="font-mono">python -m app.cli reset-password</code> on the server.</p>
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
      <DevicesCard />
    </>
  );
}
