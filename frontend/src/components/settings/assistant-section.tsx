"use client";

import { useState } from "react";
import { Brain } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";
import { StatusBadge } from "@/components/fp/status-badge";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Field, SecretField, SettingsCard, selectClass } from "@/components/settings/fields";
import { useSettingsForm } from "@/components/settings/use-settings-form";
import { api, type AiTestResult } from "@/lib/api";
import { useClearSetting } from "@/hooks/use-settings-data";

const KEYS = [
  "ai_enabled", "ai_provider", "ai_api_key", "ai_model", "ai_base_url", "ai_endpoint", "ai_auth_header", "ai_search_url",
] as const;

/** Bring-your-own-model fallback for categorization: rules, merchants, history and the local
 *  classifier run first, only what none of them can place goes to this model. */
export function AssistantSection() {
  const f = useSettingsForm(KEYS, "Categorization model saved");
  const clear = useClearSetting();
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState<AiTestResult | null>(null);
  const [testError, setTestError] = useState<string | null>(null);

  const enabled = f.value("ai_enabled") !== "0";
  const raw = f.value("ai_provider");
  const provider = raw !== "" ? raw : f.value("ai_endpoint") ? "custom" : "anthropic";

  const test = async () => {
    setTesting(true); setResult(null); setTestError(null);
    try {
      if (f.dirty && !(await f.save())) return;
      const r = await api.testAiCategorization();
      setResult(r);
      if (!r.ok) setTestError(r.error || "The test failed.");
    } catch (err) {
      setTestError(err instanceof Error ? err.message : "The connection could not be tested.");
    } finally {
      setTesting(false);
    }
  };

  const text = (key: (typeof KEYS)[number], label: string, placeholder?: string, hint?: string) => (
    <Field label={label} hint={hint}>
      {(p) => <Input {...p} value={f.value(key)} onChange={(e) => f.set(key, e.target.value)} placeholder={placeholder} />}
    </Field>
  );
  const secret = (key: (typeof KEYS)[number], label: string, placeholder?: string, hint?: string) => (
    <SecretField
      label={label} isSet={f.isSet(key)} value={f.value(key)} onChange={(v) => f.set(key, v)} placeholder={placeholder} hint={hint}
      onRemove={() => clear.mutate(key, { onSuccess: () => toast.add({ title: "Removed", type: "success", timeout: 3000 }) })}
    />
  );

  return (
    <SettingsCard
      id="categorization"
      icon={Brain}
      title="Categorization model"
      description="Optional. Only merchant names and amounts of transactions that no rule can place are sent to it."
      action={<StatusBadge status={enabled ? "on-track" : "pending"} label={enabled ? "On" : "Off"} />}
    >
      {f.failed ? (
        <ErrorState title="Settings could not be loaded" message="Reload the page to try again." onRetry={() => void f.query.refetch()} />
      ) : f.loading ? (
        <LoadingBlock><Skeleton className="h-48" /></LoadingBlock>
      ) : (
        <form onSubmit={(e) => { e.preventDefault(); void f.save(); }} className="flex flex-col gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Use a model">
              {(p) => (
                <select {...p} className={selectClass} value={enabled ? "1" : "0"} onChange={(e) => f.set("ai_enabled", e.target.value)}>
                  <option value="1">On</option>
                  <option value="0">Off</option>
                </select>
              )}
            </Field>
            <Field label="Provider">
              {(p) => (
                <select {...p} className={selectClass} value={provider} disabled={!enabled} onChange={(e) => f.set("ai_provider", e.target.value)}>
                  <option value="anthropic">Anthropic API</option>
                  <option value="openai">OpenAI-compatible</option>
                  <option value="custom">Custom gateway</option>
                </select>
              )}
            </Field>
          </div>
          {enabled && (
            <div className="grid gap-4 sm:grid-cols-2">
              {provider === "openai" && <div className="sm:col-span-2">{text("ai_base_url", "Base URL", "https://api.example.com/v1")}</div>}
              {provider === "custom" && <div className="sm:col-span-2">{text("ai_endpoint", "Endpoint URL", "https://agent.example.com/analyze")}</div>}
              {provider === "custom"
                ? secret("ai_auth_header", "Auth header", "Bearer your-token")
                : secret("ai_api_key", "API key", "sk-...", provider === "openai" ? "Some servers need no key. Leave it empty." : undefined)}
              {text("ai_model", "Model")}
              <div className="sm:col-span-2">{text("ai_search_url", "Merchant search URL", "http://search.example:8082", "Optional. Unknown merchants are looked up here to give the model context.")}</div>
            </div>
          )}
          <div className="flex flex-wrap gap-2">
            <Button type="submit" disabled={!f.dirty || f.saving}>{f.saving ? "Saving…" : "Save"}</Button>
            <Button type="button" variant="outline" disabled={testing || !enabled} onClick={() => void test()}>
              {testing ? "Testing…" : "Test connection"}
            </Button>
          </div>
          {result?.ok && (
            <div role="status" className="rounded-lg bg-gain/12 px-3.5 py-2.5 text-[13px] text-gain">
              <p>Connected: {result.provider} / {result.model}, {result.latency_ms} ms</p>
              {result.results.map((r, i) => <p key={i} className="type-meta">{r.merchant} to {r.category} ({Math.round(r.confidence * 100)}%)</p>)}
            </div>
          )}
          {testError && <p role="alert" className="rounded-lg bg-loss/12 px-3.5 py-2.5 text-[13px] text-loss">{testError}</p>}
        </form>
      )}
    </SettingsCard>
  );
}
