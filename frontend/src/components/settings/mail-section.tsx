"use client";

import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Mail, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";
import { StatusBadge } from "@/components/fp/status-badge";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Field, SecretField, SettingsCard } from "@/components/settings/fields";
import { useSettingsForm } from "@/components/settings/use-settings-form";
import { api } from "@/lib/api";
import { amount, fullDate, time } from "@/lib/format";
import { settingsKeys, useClearSetting, useSyncStatusQuery } from "@/hooks/use-settings-data";
import { invalidateMoney } from "@/hooks/use-screen-data";

const KEYS = [
  "mail_imap_host", "mail_imap_port", "mail_username", "mail_password", "mail_folder",
  "mail_poll_minutes", "mail_sender_overrides", "mail_trusted_authserv",
] as const;

export function MailSection() {
  const f = useSettingsForm(KEYS, "Mail reader saved");
  const status = useSyncStatusQuery();
  const clear = useClearSetting();
  const qc = useQueryClient();
  const [polling, setPolling] = useState(false);
  const mail = status.data?.find((s) => s.source === "mail");
  const configured = f.isSet("mail_imap_host") && f.isSet("mail_username") && f.isSet("mail_password");

  const poll = async () => {
    setPolling(true);
    try {
      if (f.dirty && !(await f.save())) return;
      const r = await api.syncMail();
      toast.add({
        title: "Mailbox checked",
        description: r.balance !== null ? `${r.new_transactions} new. Balance CHF ${amount(r.balance)}.` : `${r.new_transactions} new.${r.errors.length ? ` ${r.errors.join(", ")}` : ""}`,
        type: r.errors.length ? "error" : "success",
      });
      invalidateMoney(qc);
    } catch (err) {
      toast.add({ title: "The mailbox could not be checked", description: err instanceof Error ? err.message : undefined, type: "error" });
    } finally {
      setPolling(false);
      void qc.invalidateQueries({ queryKey: settingsKeys.syncStatus() });
    }
  };

  const text = (key: (typeof KEYS)[number], label: string, extra: { placeholder?: string; hint?: string; inputMode?: "numeric" } = {}) => (
    <Field label={label} hint={extra.hint}>
      {(p) => <Input {...p} inputMode={extra.inputMode} value={f.value(key)} onChange={(e) => f.set(key, e.target.value)} placeholder={extra.placeholder} />}
    </Field>
  );

  return (
    <SettingsCard
      id="mail"
      icon={Mail}
      title="Mail reader"
      description="Reads bank and card notification mails from your mailbox. Passwords stay on the server and are never shown again."
      action={
        f.loading ? null : configured
          ? (mail?.status === "failed" ? <StatusBadge status="over" label="Failing" /> : <StatusBadge status="on-track" label="Connected" />)
          : <StatusBadge status="pending" label="Not set up" />
      }
    >
      {f.failed ? (
        <ErrorState title="Mail settings could not be loaded" message="Reload the page to try again." onRetry={() => void f.query.refetch()} />
      ) : f.loading ? (
        <LoadingBlock><Skeleton className="h-56" /></LoadingBlock>
      ) : (
        <>
          <dl className="grid grid-cols-[auto_1fr] gap-x-6 gap-y-1.5 rounded-lg bg-muted px-3.5 py-3 text-[13px]">
            <dt className="text-muted-foreground">Last checked</dt>
            <dd className="text-right font-[600]">{mail?.synced_at ? `${fullDate(mail.synced_at)} ${time(mail.synced_at)}` : "Never"}</dd>
            {mail?.status === "failed" && mail.error_message && (
              <>
                <dt className="text-muted-foreground">Last error</dt>
                <dd className="text-right font-[600] text-loss">{mail.error_message}</dd>
              </>
            )}
          </dl>
          <form
            onSubmit={(e) => { e.preventDefault(); void f.save(); }}
            className="grid gap-4 sm:grid-cols-2"
          >
            {text("mail_imap_host", "IMAP server", { placeholder: "imap.example.com" })}
            {text("mail_imap_port", "IMAP port", { placeholder: "993", inputMode: "numeric" })}
            {text("mail_username", "Mailbox")}
            <SecretField
              label="Password or app password"
              isSet={f.isSet("mail_password")}
              value={f.value("mail_password")}
              onChange={(v) => f.set("mail_password", v)}
              onRemove={() => clear.mutate("mail_password", { onSuccess: () => toast.add({ title: "Password removed", type: "success", timeout: 3000 }) })}
            />
            {text("mail_folder", "Folder", { placeholder: "INBOX" })}
            {text("mail_poll_minutes", "Check every (minutes)", { placeholder: "5", hint: "0 checks only when you press Check now.", inputMode: "numeric" })}
            <div className="sm:col-span-2">{text("mail_sender_overrides", "Sender addresses per connector (JSON)", { placeholder: '{"valiant_mail": "noreply@bank.example"}' })}</div>
            <div className="sm:col-span-2">{text("mail_trusted_authserv", "Provider authentication host", { placeholder: "mx.example.com" })}</div>
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              <Button type="submit" disabled={!f.dirty || f.saving}>{f.saving ? "Saving…" : "Save mail reader"}</Button>
              <Button type="button" variant="outline" disabled={polling || !configured} onClick={() => void poll()}>
                <RefreshCw className={polling ? "animate-spin" : undefined} data-icon="inline-start" aria-hidden="true" />
                Check now
              </Button>
            </div>
          </form>
        </>
      )}
    </SettingsCard>
  );
}
