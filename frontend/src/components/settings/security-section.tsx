"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import QRCode from "qrcode";
import { api, ApiError, type TotpSetup } from "@/lib/api";
import { useAuth, ME_KEY } from "@/lib/auth";
import { GlassCard } from "@/components/glass-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { ShieldCheck } from "lucide-react";

const LABEL = "text-[12px] font-semibold text-muted-foreground block mb-1.5 uppercase tracking-wide";

function message(err: unknown, fallback: string): string {
  if (err instanceof ApiError && err.status === 429) return "Too many attempts. Wait a few minutes.";
  if (err instanceof ApiError && err.status === 401) return "Password or code not accepted.";
  return err instanceof ApiError ? err.message : fallback;
}

// The QR code is drawn in the browser from the otpauth URI; the secret never
// leaves this page.
function Qr({ uri }: { uri: string }) {
  const [src, setSrc] = useState("");
  useEffect(() => {
    let live = true;
    QRCode.toDataURL(uri, { margin: 1, width: 192 }).then((d) => { if (live) setSrc(d); }).catch(() => {});
    return () => { live = false; };
  }, [uri]);
  // eslint-disable-next-line @next/next/no-img-element
  return src ? <img src={src} alt="TOTP QR code" width={192} height={192} className="rounded-lg bg-white" /> : null;
}

export function SecuritySection() {
  const { user } = useAuth();
  const queryClient = useQueryClient();
  const router = useRouter();
  const enabled = !!user?.totp_enabled;

  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const [disabling, setDisabling] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const run = async (fn: () => Promise<void>, fallback: string) => {
    setError(""); setBusy(true);
    try { await fn(); } catch (err) { setError(message(err, fallback)); } finally { setBusy(false); }
  };

  const startSetup = () => run(async () => {
    setSetup(await api.totpSetup(password));
    setPassword("");
  }, "Could not start setup.");

  const confirmSetup = () => run(async () => {
    const r = await api.totpEnable(code.trim());
    setRecoveryCodes(r.recovery_codes);
    setSetup(null); setCode("");
    await queryClient.invalidateQueries({ queryKey: ME_KEY });
  }, "Could not enable two-factor sign-in.");

  const disable = () => run(async () => {
    await api.totpDisable(password, code.trim());
    setPassword(""); setCode(""); setDisabling(false);
    await queryClient.invalidateQueries({ queryKey: ME_KEY });
  }, "Could not disable two-factor sign-in.");

  const signOutEverywhere = async () => {
    if (!confirm("Sign out of every device, including this one?")) return;
    const revokeKeys = confirm("Also revoke every agent key (assistants and the phone forwarder)?");
    await run(async () => {
      await api.logoutAll(revokeKeys);
      queryClient.clear();
      router.push("/login");
    }, "Could not sign out.");
  };

  return (
    <GlassCard delay={0.08}>
      <div className="flex items-center gap-3 mb-4">
        <div className="h-10 w-10 rounded-xl bg-accent flex items-center justify-center">
          <ShieldCheck className="h-5 w-5 text-muted-foreground" />
        </div>
        <div>
          <h2 className="text-[16px] font-semibold">Security</h2>
          <p className="text-[12px] text-muted-foreground">
            Two-factor sign-in: {enabled ? "on" : "off"}
          </p>
        </div>
      </div>

      {recoveryCodes && (
        <div className="mb-4 p-3 rounded-xl bg-amber-500/10 border border-amber-500/30">
          <p className="text-[12px] text-amber-600 dark:text-amber-400 font-semibold mb-2">
            Recovery codes. Store them somewhere safe: each works once and they will not be shown again.
          </p>
          <ul className="grid grid-cols-2 gap-1 font-mono text-[13px] select-all">
            {recoveryCodes.map((c) => <li key={c}>{c}</li>)}
          </ul>
          <Button className="mt-3 rounded-xl" onClick={() => setRecoveryCodes(null)}>I have saved them</Button>
        </div>
      )}

      {!enabled && !setup && (
        <div className="max-w-sm space-y-3">
          <div>
            <label className={LABEL}>Current password</label>
            <Input type="password" autoComplete="current-password" value={password}
              onChange={(e) => setPassword(e.target.value)} className="rounded-xl h-11" />
          </div>
          <Button onClick={startSetup} disabled={busy || !password} className="rounded-xl">
            Enable two-factor sign-in
          </Button>
        </div>
      )}

      {!enabled && setup && (
        <div className="space-y-3">
          <p className="text-[13px]">
            Scan the code with an authenticator app, or enter the secret by hand, then confirm with a code.
          </p>
          <Qr uri={setup.otpauth_uri} />
          <p className="text-[12px] text-muted-foreground">Secret</p>
          <code className="block text-[13px] font-mono break-all select-all">{setup.secret}</code>
          <p className="text-[12px] text-muted-foreground">URI</p>
          <code className="block text-[11px] font-mono break-all select-all">{setup.otpauth_uri}</code>
          <div className="max-w-xs">
            <label className={LABEL}>6-digit code</label>
            <Input value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric"
              autoComplete="one-time-code" className="rounded-xl h-11" />
          </div>
          <div className="flex gap-2">
            <Button onClick={confirmSetup} disabled={busy || !code.trim()} className="rounded-xl">Confirm</Button>
            <Button variant="outline" onClick={() => { setSetup(null); setCode(""); }} className="rounded-xl">Cancel</Button>
          </div>
        </div>
      )}

      {enabled && !disabling && (
        <Button variant="outline" onClick={() => setDisabling(true)} className="rounded-xl">
          Disable two-factor sign-in
        </Button>
      )}

      {enabled && disabling && (
        <div className="max-w-sm space-y-3">
          <div>
            <label className={LABEL}>Current password</label>
            <Input type="password" autoComplete="current-password" value={password}
              onChange={(e) => setPassword(e.target.value)} className="rounded-xl h-11" />
          </div>
          <div>
            <label className={LABEL}>6-digit code</label>
            <Input value={code} onChange={(e) => setCode(e.target.value)} inputMode="numeric"
              autoComplete="one-time-code" className="rounded-xl h-11" />
          </div>
          <div className="flex gap-2">
            <Button variant="destructive" onClick={disable} disabled={busy || !password || !code.trim()} className="rounded-xl">
              Disable
            </Button>
            <Button variant="outline" onClick={() => { setDisabling(false); setPassword(""); setCode(""); }} className="rounded-xl">
              Cancel
            </Button>
          </div>
        </div>
      )}

      {error && <p className="mt-3 text-[13px] text-loss">{error}</p>}

      <div className="mt-5 pt-4 border-t border-border">
        <Button variant="outline" onClick={signOutEverywhere} disabled={busy} className="rounded-xl">
          Sign out everywhere
        </Button>
      </div>
    </GlassCard>
  );
}
