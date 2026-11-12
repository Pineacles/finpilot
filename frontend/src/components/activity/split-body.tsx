"use client";

import { useState } from "react";
import { ArrowLeft, Check, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { CategoryPicker } from "@/components/activity/category-picker";
import { parseAmount, splitIsValid } from "@/lib/activity";
import { amount } from "@/lib/format";
import { toast } from "@/components/ui/toast";
import { useSaveSplit } from "@/hooks/use-screen-data";
import type { ToneCategory, TransactionDetail } from "@/lib/types";
import { cn } from "@/lib/utils";

interface Part { key: number; categoryId: string | null; amount: string }

/** The split editor: parts must add up to the full amount before Save is enabled. Save stores the parts
 *  (PUT .../splits); statistics and budgets then count them instead of the transaction's category. */
export function SplitBody({ d, categories, onBack }: { d: TransactionDetail; categories: readonly ToneCategory[]; onBack: () => void }) {
  const total = Math.abs(d.amount);
  const existing = d.splits ?? [];
  const [parts, setParts] = useState<Part[]>(
    existing.length >= 2
      ? existing.map((s, i) => ({ key: i + 1, categoryId: s.category_id, amount: String(s.amount) }))
      : [
          { key: 1, categoryId: d.category_id, amount: String(total) },
          { key: 2, categoryId: null, amount: "" },
        ],
  );
  const [nextKey, setNextKey] = useState(Math.max(existing.length, 2) + 1);
  const save = useSaveSplit();
  const [error, setError] = useState<string | null>(null);
  const values = parts.map((p) => parseAmount(p.amount));
  const sum = values.reduce((s, v) => (Number.isNaN(v) ? s : s + v), 0);
  const left = Math.round((total - sum) * 100) / 100;
  const valid = splitIsValid(d.amount, values) && parts.every((p) => p.categoryId);

  async function onSave() {
    setError(null);
    try {
      await save.mutateAsync({ id: d.id, parts: parts.map((p, i) => ({ category_id: p.categoryId as string, amount: values[i] })) });
      toast.add({ title: "Split saved", type: "success", timeout: 4000 });
      onBack();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The split could not be saved.");
    }
  }
  async function onRemove() {
    setError(null);
    try {
      await save.mutateAsync({ id: d.id, parts: null });
      toast.add({ title: "Split removed", type: "success", timeout: 4000 });
      onBack();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The split could not be removed.");
    }
  }

  const update = (key: number, patch: Partial<Part>) => setParts((ps) => ps.map((p) => (p.key === key ? { ...p, ...patch } : p)));

  return (
    <div className="flex flex-col gap-5 pt-2">
      <header className="flex items-center justify-between gap-3 pr-10">
        <div className="flex min-w-0 items-center gap-2">
          <Button variant="ghost" size="icon" onClick={onBack} aria-label="Back to the transaction">
            <ArrowLeft aria-hidden="true" />
          </Button>
          <h2 className="truncate text-[17px] font-[650]">Split <span translate="no">{d.merchant}</span></h2>
        </div>
        <span className="type-meta text-muted-foreground tabular-nums">{amount(total)}</span>
      </header>

      <ul className="flex flex-col gap-3">
        {parts.map((p, i) => (
          <li key={p.key} className="grid grid-cols-[1fr_112px_44px] items-end gap-2">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`part-cat-${p.key}`}>Category</Label>
              <CategoryPicker id={`part-cat-${p.key}`} categories={categories} value={p.categoryId} onChange={(id) => update(p.key, { categoryId: id })} />
            </div>
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`part-amt-${p.key}`}>Amount</Label>
              <Input id={`part-amt-${p.key}`} inputMode="decimal" value={p.amount} onChange={(e) => update(p.key, { amount: e.target.value })} className="text-right tabular-nums" />
            </div>
            <Button variant="ghost" size="icon" disabled={parts.length <= 2} onClick={() => setParts((ps) => ps.filter((x) => x.key !== p.key))} aria-label={`Remove part ${i + 1}`}>
              <X aria-hidden="true" />
            </Button>
          </li>
        ))}
      </ul>

      <Button variant="ghost" onClick={() => { setParts((ps) => [...ps, { key: nextKey, categoryId: null, amount: "" }]); setNextKey((k) => k + 1); }} className="self-center">
        <Plus aria-hidden="true" />
        Add a part
      </Button>

      <p role="status" className={cn("flex items-center gap-2 rounded-lg border px-3 py-2.5 text-[13px]", left === 0 && sum > 0 ? "border-border bg-card text-foreground" : "border-border bg-muted text-muted-foreground")}>
        {left === 0 && sum > 0 ? (
          <><Check className="size-4 shrink-0 text-gain" aria-hidden="true" /><span>Parts add up to <strong className="tabular-nums">{amount(total)}</strong>, the full amount</span></>
        ) : (
          <span>Parts add up to <strong className="tabular-nums">{amount(sum)}</strong>. {left > 0 ? `${amount(left)} left.` : `${amount(-left)} too much.`}</span>
        )}
      </p>

      <div className="flex flex-col gap-2">
        {error && <p role="alert" className="type-meta text-center text-destructive">{error}</p>}
        <Button disabled={!valid || save.isPending} onClick={() => void onSave()} className="w-full">
          {save.isPending ? "Saving…" : "Save split"}
        </Button>
        {existing.length > 0 && (
          <Button variant="ghost" disabled={save.isPending} onClick={() => void onRemove()} className="w-full">Remove split</Button>
        )}
      </div>
    </div>
  );
}
