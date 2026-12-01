"use client";

import { useMemo, useState } from "react";
import { AlertCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/checkbox";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { toast } from "@/components/ui/toast";
import { ActionSheet } from "@/components/names/action-sheet";
import { selectClass } from "@/components/settings/fields";
import { useMerchantsQuery } from "@/hooks/queries";
import { useNameTransactions, useNamesMutation } from "@/hooks/use-names";
import { useToneCategoriesQuery } from "@/hooks/use-screen-data";
import { amount, fullDate } from "@/lib/format";
import { groupCategories } from "@/lib/categories";
import { namesApi, type NameResult, type NameRow } from "@/lib/names-api";

export type NameMode = "rename" | "category" | "merge" | "split";

const TITLE: Record<NameMode, string> = {
  rename: "Rename this shop",
  category: "Change the category",
  merge: "Merge with another shop",
  split: "Split out lines",
};

/** The four actions on a name row. Every action applies to all lines of the row; a category the owner
 *  set by hand on a line is skipped first and replaced only after the owner agrees. */
export function NameActions({ row, mode, others, onClose }: { row: NameRow | null; mode: NameMode | null; others: readonly NameRow[]; onClose: () => void }) {
  return (
    <ActionSheet open={!!row && !!mode} onOpenChange={(o) => { if (!o) onClose(); }} title={mode ? TITLE[mode] : ""} description={row ? row.examples[0] : undefined}>
      {row && mode && <Body key={`${row.key}:${mode}`} row={row} mode={mode} others={others} onClose={onClose} />}
    </ActionSheet>
  );
}

function Body({ row, mode, others, onClose }: { row: NameRow; mode: NameMode; others: readonly NameRow[]; onClose: () => void }) {
  const merchants = useMerchantsQuery();
  const categories = useToneCategoriesQuery();
  const lines = useNameTransactions(mode === "split" ? row.key : null);
  const rename = useNamesMutation((v: Parameters<typeof namesApi.rename>[0]) => namesApi.rename(v));
  const category = useNamesMutation((v: Parameters<typeof namesApi.category>[0]) => namesApi.category(v));
  const merge = useNamesMutation((v: Parameters<typeof namesApi.merge>[0]) => namesApi.merge(v));

  const [name, setName] = useState(row.merchant);
  const [categoryId, setCategoryId] = useState(row.category_id ?? "");
  const [target, setTarget] = useState("");
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [asked, setAsked] = useState<{ n: number; retry: () => void } | null>(null);
  const groups = useMemo(() => groupCategories(categories.data ?? []), [categories.data]);
  const pending = rename.isPending || category.isPending || merge.isPending;

  const done = (r: NameResult, retry: (overwrite: boolean) => Promise<NameResult>) => {
    if (r.skipped_user_set > 0) {
      setAsked({ n: r.skipped_user_set, retry: () => { void run(() => retry(true)); } });
      return;
    }
    toast.add({ title: `${r.updated} ${r.updated === 1 ? "line" : "lines"} updated`, type: "success", timeout: 4000 });
    onClose();
  };
  const run = async (call: () => Promise<NameResult>, retry?: (o: boolean) => Promise<NameResult>) => {
    setError(null);
    try {
      const r = await call();
      if (retry) done(r, retry);
      else { toast.add({ title: `${r.updated} ${r.updated === 1 ? "line" : "lines"} updated`, type: "success", timeout: 4000 }); onClose(); }
    } catch (e) {
      setError(e instanceof Error ? e.message : "The change could not be saved.");
    }
  };

  let form: React.ReactNode = null;
  let submit: (() => void) | null = null;
  let ready = false;
  if (mode === "rename") {
    const go = (o: boolean) => rename.mutateAsync({ key: row.key, merchant_name: name.trim(), overwrite_user_set: o });
    submit = () => void run(() => go(false), go);
    ready = name.trim() !== "";
    form = (
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="nm-name">Merchant name</Label>
        <Input id="nm-name" list="nm-merchants" value={name} onChange={(e) => setName(e.target.value)} className="bg-card text-base" translate="no" autoFocus />
        <datalist id="nm-merchants">{(merchants.data ?? []).map((m) => <option key={m.id} value={m.name} />)}</datalist>
        <p className="type-meta text-muted-foreground">Pick an existing merchant or type a new one. Future imports with this bank text get this name.</p>
      </div>
    );
  } else if (mode === "category") {
    const go = (o: boolean) => category.mutateAsync({ key: row.key, category_id: categoryId, overwrite_user_set: o });
    submit = () => void run(() => go(false), go);
    ready = categoryId !== "";
    form = (
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="nm-cat">Category</Label>
        <select id="nm-cat" value={categoryId} onChange={(e) => setCategoryId(e.target.value)} className={selectClass}>
          <option value="">Choose a category</option>
          {groups.map((g) => (
            <optgroup key={g.id} label={g.name}>
              <option value={g.id}>{g.name}</option>
              {g.children.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </optgroup>
          ))}
        </select>
      </div>
    );
  } else if (mode === "merge") {
    const go = (o: boolean) => merge.mutateAsync({ from_key: row.key, into_key: target, overwrite_user_set: o });
    submit = () => void run(() => go(false), go);
    ready = target !== "";
    form = (
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="nm-target">Same shop as</Label>
        <select id="nm-target" value={target} onChange={(e) => setTarget(e.target.value)} className={selectClass}>
          <option value="">Choose a shop</option>
          {others.filter((o) => o.key !== row.key).map((o) => <option key={o.key} value={o.key}>{o.merchant || o.examples[0]} ({o.count})</option>)}
        </select>
        <p className="type-meta text-muted-foreground">These lines take that shop&apos;s name and category.</p>
      </div>
    );
  } else {
    const go = (o: boolean) => rename.mutateAsync({ transaction_ids: [...picked], merchant_name: name.trim(), overwrite_user_set: o });
    submit = () => void run(() => go(false), go);
    ready = picked.size > 0 && name.trim() !== "";
    form = (
      <div className="flex flex-col gap-3">
        <div className="flex flex-col gap-1.5">
          <Label htmlFor="nm-split-name">Name the chosen lines</Label>
          <Input id="nm-split-name" list="nm-merchants" value={name} onChange={(e) => setName(e.target.value)} className="bg-card text-base" translate="no" />
          <datalist id="nm-merchants">{(merchants.data ?? []).map((m) => <option key={m.id} value={m.name} />)}</datalist>
        </div>
        {lines.isLoading ? <Spinner aria-label="Loading" /> : (
          <ul className="flex max-h-[50vh] flex-col divide-y divide-border/60 overflow-y-auto rounded-lg border border-border bg-card">
            {(lines.data ?? []).map((t) => (
              <li key={t.id} className="flex items-start gap-2 px-3 py-2">
                <Checkbox id={`sp-${t.id}`} checked={picked.has(t.id)} onCheckedChange={(v) => setPicked((s) => { const n = new Set(s); if (v === true) n.add(t.id); else n.delete(t.id); return n; })} />
                <Label htmlFor={`sp-${t.id}`} className="flex min-w-0 flex-1 flex-col gap-0.5 font-normal">
                  <span className="mono truncate text-[12px]" title={t.raw}>{t.raw}</span>
                  <span className="type-meta text-muted-foreground">{fullDate(t.date)}, {amount(t.amount)}</span>
                </Label>
              </li>
            ))}
          </ul>
        )}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-4 pt-1">
      {form}
      {asked && (
        <div role="alert" className="flex flex-col gap-2 rounded-lg bg-muted p-3 text-[13px]">
          <span>{asked.n} {asked.n === 1 ? "line has" : "lines have"} a category you chose yourself. They kept it.</span>
          <Button size="sm" variant="outline" className="self-start" onClick={asked.retry} disabled={pending}>Replace those too</Button>
        </div>
      )}
      {error && (
        <div role="alert" className="flex items-start gap-2 rounded-lg bg-destructive/10 p-3 text-[13px] text-destructive">
          <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
          {error}
        </div>
      )}
      <div className="flex justify-end gap-2">
        <Button variant="outline" onClick={onClose}>{asked ? "Close" : "Cancel"}</Button>
        {!asked && (
          <Button onClick={() => submit?.()} disabled={!ready || pending}>
            {pending && <Spinner aria-hidden="true" />}
            Save
          </Button>
        )}
      </div>
    </div>
  );
}
