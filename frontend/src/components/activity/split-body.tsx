"use client";

import { useState } from "react";
import { ArrowLeft, Check, Plus, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { CategoryPicker } from "@/components/activity/category-picker";
import { parseAmount, splitIsValid } from "@/lib/activity";
import { amount } from "@/lib/format";
import type { ToneCategory, TransactionDetail } from "@/lib/types";
import { cn } from "@/lib/utils";

interface Part { key: number; categoryId: string | null; amount: string }

/** The split editor: parts must add up to the full amount before Save is enabled. The server has no
 *  split yet, so Save stays disabled and says so; the editor is ready for the route. */
export function SplitBody({ d, categories, onBack }: { d: TransactionDetail; categories: readonly ToneCategory[]; onBack: () => void }) {
  const total = Math.abs(d.amount);
  const [parts, setParts] = useState<Part[]>([
    { key: 1, categoryId: d.category_id, amount: String(total) },
    { key: 2, categoryId: null, amount: "" },
  ]);
  const [nextKey, setNextKey] = useState(3);
  const values = parts.map((p) => parseAmount(p.amount));
  const sum = values.reduce((s, v) => (Number.isNaN(v) ? s : s + v), 0);
  const left = Math.round((total - sum) * 100) / 100;
  const valid = splitIsValid(d.amount, values) && parts.every((p) => p.categoryId);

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
        <Button disabled aria-describedby="split-note" className="w-full">Save split</Button>
        <p id="split-note" className="type-meta text-center text-muted-foreground">
          {valid ? "The parts are ready, but this server cannot store a split yet." : "Splitting needs a server update that is not available yet."}
        </p>
      </div>
    </div>
  );
}
