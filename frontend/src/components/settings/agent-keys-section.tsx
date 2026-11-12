"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Check, Copy, Key, Plus } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { IconChip } from "@/components/fp/card-heading";
import { Field, SettingsCard, selectClass } from "@/components/settings/fields";
import { api, ApiError, type AgentKey, type AgentKeyCreated, type AgentScope } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { listDate, time } from "@/lib/format";
import { settingsKeys, useAgentKeysQuery } from "@/hooks/use-settings-data";

const SCOPE_HELP: Record<AgentScope, string> = {
  read: "Reads your data",
  write: "Reads and changes your data",
  ingest: "Only sends notifications in",
};

function used(k: AgentKey): string {
  return k.last_used_at ? `used ${listDate(k.last_used_at)} ${time(k.last_used_at)}` : "never used";
}

function createError(err: unknown): string {
  if (err instanceof ApiError && err.status === 429) return "Too many attempts. Wait a few minutes.";
  if (err instanceof ApiError && err.status === 401) return "Password or code not accepted.";
  return err instanceof Error ? err.message : "The key could not be created.";
}

function NewKeyDialog({ open, onOpenChange, totp, onCreated }: { open: boolean; onOpenChange: (o: boolean) => void; totp: boolean; onCreated: (k: AgentKeyCreated) => void }) {
  const [name, setName] = useState("");
  const [scope, setScope] = useState<AgentScope>("read");
  const [source, setSource] = useState("");
  const [days, setDays] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(""); setBusy(true);
    try {
      const n = days.trim() ? Number(days) : undefined;
      const created = await api.createAgentKey({
        name: name.trim(), scope, password,
        ...(totp ? { code: code.trim() } : {}),
        ...(scope === "ingest" ? { ingest_source: source.trim() } : {}),
        ...(n ? { expires_days: n } : {}),
      });
      setName(""); setSource(""); setDays(""); setPassword(""); setCode("");
      onCreated(created);
    } catch (err) {
      setError(createError(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!busy) onOpenChange(o); }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>New agent key</DialogTitle>
          <DialogDescription>Confirm with your password{totp ? " and a code from your authenticator" : ""}. The key is shown once.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="flex flex-col gap-4">
          <Field label="Name">{(p) => <Input {...p} value={name} onChange={(e) => setName(e.target.value)} maxLength={100} required placeholder="Home assistant" />}</Field>
          <Field label="Access" hint={SCOPE_HELP[scope]}>
            {(p) => (
              <select {...p} className={selectClass} value={scope} onChange={(e) => setScope(e.target.value as AgentScope)}>
                <option value="read">Read</option>
                <option value="write">Write</option>
                <option value="ingest">Ingest</option>
              </select>
            )}
          </Field>
          {scope === "ingest" && (
            <Field label="Source name" hint="Lowercase letters, digits and underscores, up to 32.">
              {(p) => <Input {...p} value={source} onChange={(e) => setSource(e.target.value)} pattern="[a-z0-9_]{1,32}" required placeholder="phone_forwarder" className="font-mono" />}
            </Field>
          )}
          <Field label="Expires after (days)" hint="Empty uses 90 days.">
            {(p) => <Input {...p} type="number" inputMode="numeric" min={1} max={3650} value={days} onChange={(e) => setDays(e.target.value)} placeholder="90" />}
          </Field>
          <Field label="Your password">
            {(p) => <Input {...p} type="password" autoComplete="current-password" required value={password} onChange={(e) => setPassword(e.target.value)} />}
          </Field>
          {totp && (
            <Field label="Authenticator code">
              {(p) => <Input {...p} inputMode="numeric" autoComplete="one-time-code" required maxLength={16} value={code} onChange={(e) => setCode(e.target.value)} className="font-mono" />}
            </Field>
          )}
          {error && <p role="alert" className="text-[13px] text-loss">{error}</p>}
          <Button type="submit" disabled={busy || !name.trim() || !password || (totp && !code.trim())}>{busy ? "Creating…" : "Create key"}</Button>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function NewKeyShown({ created, onDone }: { created: AgentKeyCreated; onDone: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(created.key);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.add({ title: "Copy failed", description: "Select the key and copy it by hand.", type: "error" });
    }
  };
  return (
    <div role="status" className="flex flex-col gap-2.5 rounded-lg bg-warning/12 px-3.5 py-3">
      <p className="text-[13px] font-[600] text-warning">Key &quot;{created.name}&quot; created. Copy it now: it is not shown again.</p>
      <code className="break-all rounded-md bg-card px-2.5 py-2 font-mono text-[12.5px] select-all">{created.key}</code>
      <div className="flex gap-2">
        <Button size="sm" variant="outline" onClick={() => void copy()}>
          {copied ? <Check data-icon="inline-start" aria-hidden="true" /> : <Copy data-icon="inline-start" aria-hidden="true" />}
          {copied ? "Copied" : "Copy key"}
        </Button>
        <Button size="sm" onClick={onDone}>I have saved it</Button>
      </div>
    </div>
  );
}

export function AgentKeysSection() {
  const { user } = useAuth();
  const qc = useQueryClient();
  const keys = useAgentKeysQuery();
  const [creating, setCreating] = useState(false);
  const [created, setCreated] = useState<AgentKeyCreated | null>(null);
  const [revoking, setRevoking] = useState<AgentKey | null>(null);

  const revoke = async () => {
    const k = revoking;
    setRevoking(null);
    if (!k) return;
    try {
      await api.revokeAgentKey(k.id);
      toast.add({ title: `${k.name} revoked`, type: "success", timeout: 3000 });
    } catch {
      toast.add({ title: "Could not revoke the key", type: "error" });
    } finally {
      void qc.invalidateQueries({ queryKey: settingsKeys.agentKeys() });
    }
  };

  const active = (keys.data ?? []).filter((k) => !k.revoked_at);

  return (
    <SettingsCard
      id="agent-keys"
      icon={Key}
      title="Agent keys"
      description="For tools that read your data or send notifications in. A tool sends its key in the X-API-Key header."
      action={<Button variant="outline" size="sm" onClick={() => setCreating(true)}><Plus data-icon="inline-start" aria-hidden="true" />New key</Button>}
    >
      {created && <NewKeyShown created={created} onDone={() => setCreated(null)} />}
      {keys.isError ? (
        <ErrorState title="Agent keys could not be loaded" message="Reload the page to try again." onRetry={() => void keys.refetch()} />
      ) : keys.isPending ? (
        <LoadingBlock><Skeleton className="h-24" /></LoadingBlock>
      ) : active.length === 0 ? (
        <EmptyState icon={Key} title="No agent keys yet" description="Create a key to let a tool read your data or forward notifications." />
      ) : (
        <ul className="flex flex-col divide-y divide-border">
          {active.map((k) => (
            <li key={k.id} className="flex items-center gap-3 py-2.5 first:pt-0 last:pb-0">
              <IconChip icon={Key} className="size-10 rounded-[11px]" />
              <div className="min-w-0 flex-1">
                <p className="truncate text-[14px] font-[600]">{k.name}</p>
                <p className="truncate type-meta text-muted-foreground">
                  <span className="font-mono" translate="no">{k.prefix}…</span>, {k.scope}{k.ingest_source ? ` (${k.ingest_source})` : ""}, {used(k)}{k.expires_at ? `, expires ${listDate(k.expires_at)}` : ""}
                </p>
              </div>
              <Button variant="destructive" size="sm" className="h-11 px-3 md:h-8" onClick={() => setRevoking(k)} aria-label={`Revoke ${k.name}`}>Revoke</Button>
            </li>
          ))}
        </ul>
      )}

      <NewKeyDialog
        open={creating}
        onOpenChange={setCreating}
        totp={!!user?.totp_enabled}
        onCreated={(k) => { setCreating(false); setCreated(k); void qc.invalidateQueries({ queryKey: settingsKeys.agentKeys() }); }}
      />
      <AlertDialog open={revoking !== null} onOpenChange={(o) => { if (!o) setRevoking(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Revoke {revoking?.name}?</AlertDialogTitle>
            <AlertDialogDescription>Anything using this key stops working right away. This cannot be undone.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => void revoke()}>Revoke key</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </SettingsCard>
  );
}
