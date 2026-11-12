"use client";

import { useCallback, useEffect, useState } from "react";
import { api, type AgentKey, type AgentKeyCreated, type AgentScope } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { GlassCard } from "@/components/glass-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Key, Copy, ClipboardCheck, Trash2 } from "lucide-react";

const LABEL = "text-[12px] font-semibold text-muted-foreground block mb-1.5 uppercase tracking-wide";

function fmt(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString("de-CH") : "never";
}

export function AgentKeysSection() {
  const { user } = useAuth();
  const totpEnabled = !!user?.totp_enabled;
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [keys, setKeys] = useState<AgentKey[]>([]);
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [scope, setScope] = useState<AgentScope>("read");
  const [ingestSource, setIngestSource] = useState("");
  const [expiresDays, setExpiresDays] = useState("");
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<AgentKeyCreated | null>(null);
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    try {
      setKeys(await api.agentKeys());
    } catch {
      setError("Could not load agent keys.");
    }
  }, []);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const days = expiresDays.trim() ? Number(expiresDays) : undefined;
      const result = await api.createAgentKey({
        name: name.trim(),
        scope,
        password,
        ...(totpEnabled ? { code: code.trim() } : {}),
        ...(scope === "ingest" ? { ingest_source: ingestSource.trim() } : {}),
        ...(days ? { expires_days: days } : {}),
      });
      setCreated(result);
      setName(""); setIngestSource(""); setExpiresDays(""); setPassword(""); setCode("");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not create the key.");
    } finally {
      setBusy(false);
    }
  };

  const handleRevoke = async (key: AgentKey) => {
    if (!confirm(`Revoke "${key.name}"? Agents using it stop working immediately.`)) return;
    try {
      await api.revokeAgentKey(key.id);
      await load();
    } catch {
      setError("Could not revoke the key.");
    }
  };

  const copy = async (text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setError("Copy failed. Select the key and copy it by hand.");
    }
  };

  return (
    <GlassCard delay={0.06}>
      <div className="flex items-center gap-3 mb-4">
        <div className="h-10 w-10 rounded-xl bg-accent flex items-center justify-center">
          <Key className="h-5 w-5 text-muted-foreground" />
        </div>
        <div>
          <h2 className="text-[16px] font-semibold">Agent keys</h2>
          <p className="text-[12px] text-muted-foreground">
            For AI agents and the phone forwarder. Send the key in the X-API-Key header.
          </p>
        </div>
      </div>

      {created && (
        <div className="mb-4 p-3 rounded-xl bg-amber-500/10 border border-amber-500/30">
          <p className="text-[12px] text-amber-600 dark:text-amber-400 font-semibold mb-1">
            New key &quot;{created.name}&quot;. Copy it now, it will not be shown again:
          </p>
          <div className="flex items-center gap-2">
            <code className="flex-1 text-[12px] font-mono break-all select-all">{created.key}</code>
            <button
              onClick={() => copy(created.key)}
              className="h-8 px-3 rounded-lg bg-amber-500/20 hover:bg-amber-500/30 transition-colors flex items-center gap-1 text-[12px] shrink-0 cursor-pointer"
            >
              {copied
                ? <><ClipboardCheck className="h-3 w-3 text-emerald-500" />Copied</>
                : <><Copy className="h-3 w-3" />Copy</>}
            </button>
            <button
              onClick={() => setCreated(null)}
              className="h-8 px-3 rounded-lg bg-accent text-[12px] shrink-0 cursor-pointer"
            >
              Done
            </button>
          </div>
        </div>
      )}

      {keys.length === 0 ? (
        <p className="text-[13px] text-muted-foreground mb-4">No agent keys yet.</p>
      ) : (
        <div className="overflow-x-auto mb-4">
          <table className="w-full text-[13px]">
            <thead>
              <tr className="text-left text-[11px] uppercase tracking-wide text-muted-foreground">
                <th className="py-2 pr-3">Name</th>
                <th className="py-2 pr-3">Key</th>
                <th className="py-2 pr-3">Scope</th>
                <th className="py-2 pr-3">Expires</th>
                <th className="py-2 pr-3">Last used</th>
                <th className="py-2" />
              </tr>
            </thead>
            <tbody>
              {keys.map((k) => (
                <tr key={k.id} className="border-t border-border">
                  <td className="py-2 pr-3 font-medium">{k.name}</td>
                  <td className="py-2 pr-3 font-mono text-[12px]">{k.prefix}…</td>
                  <td className="py-2 pr-3">{k.scope}{k.ingest_source ? ` (${k.ingest_source})` : ""}</td>
                  <td className="py-2 pr-3">{fmt(k.expires_at).replace("never", "no expiry")}</td>
                  <td className="py-2 pr-3">{fmt(k.last_used_at)}</td>
                  <td className="py-2 text-right">
                    {k.revoked_at ? (
                      <span className="text-muted-foreground">revoked</span>
                    ) : (
                      <button
                        onClick={() => handleRevoke(k)}
                        className="inline-flex items-center gap-1 text-loss hover:underline cursor-pointer"
                      >
                        <Trash2 className="h-3.5 w-3.5" />Revoke
                      </button>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <form onSubmit={handleCreate} className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label className={LABEL}>Name</label>
          <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={100} required className="rounded-xl h-11" />
        </div>
        <div>
          <label className={LABEL}>Scope</label>
          <select
            value={scope}
            onChange={(e) => setScope(e.target.value as AgentScope)}
            className="w-full h-11 rounded-xl bg-accent px-3 text-[14px] outline-none"
          >
            <option value="read">read</option>
            <option value="write">write</option>
            <option value="ingest">ingest</option>
          </select>
        </div>
        {scope === "ingest" && (
          <div>
            <label className={LABEL}>Ingest source</label>
            <Input
              value={ingestSource}
              onChange={(e) => setIngestSource(e.target.value)}
              placeholder="viseca_push"
              pattern="[a-z0-9_]{1,32}"
              required
              className="rounded-xl h-11 font-mono"
            />
          </div>
        )}
        <div>
          <label className={LABEL}>Expires after (days, default 90)</label>
          <Input
            type="number" min={1} max={3650} placeholder="90"
            value={expiresDays}
            onChange={(e) => setExpiresDays(e.target.value)}
            className="rounded-xl h-11"
          />
        </div>
        <div>
          <label className={LABEL}>Your password</label>
          <Input
            type="password" autoComplete="current-password" required
            value={password} onChange={(e) => setPassword(e.target.value)}
            className="rounded-xl h-11"
          />
        </div>
        {totpEnabled && (
          <div>
            <label className={LABEL}>Two-factor code</label>
            <Input
              inputMode="numeric" autoComplete="one-time-code" required maxLength={16}
              value={code} onChange={(e) => setCode(e.target.value)}
              className="rounded-xl h-11 font-mono"
            />
          </div>
        )}
        <div className="sm:col-span-2 flex items-center gap-3">
          <Button type="submit" disabled={busy || !name.trim() || !password} className="rounded-xl">
            {busy ? "Creating..." : "Create key"}
          </Button>
          {error && <span className="text-[13px] text-loss">{error}</span>}
        </div>
      </form>
    </GlassCard>
  );
}
