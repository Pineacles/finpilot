"use client";

import { useState } from "react";
import { ChevronDown, Landmark, Sparkles } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Spinner } from "@/components/ui/spinner";
import { toast } from "@/components/ui/toast";
import { bankRows, patternFromRaw } from "@/lib/bank";
import { useCreateMerchant, useMerchantsQuery, useUpdateMerchant } from "@/hooks/queries";
import type { TransactionDetail } from "@/lib/types";

/** "From the bank": exactly what the bank sent, so a wrong name can be fixed from the source text.
 *  Open by default, collapsible. The text is selectable; "This text is..." teaches a merchant rule. */
export function BankSection({ d }: { d: TransactionDetail }) {
  const rows = bankRows(d);
  const description = d.bank?.description?.trim() ?? "";
  const [teaching, setTeaching] = useState(false);
  if (!d.bank || (rows.length === 0 && !description)) return null;
  return (
    <details open className="group flex flex-col gap-2.5">
      <summary className="flex cursor-pointer list-none items-center gap-2 rounded-md outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring [&::-webkit-details-marker]:hidden">
        <Landmark className="size-4 text-muted-foreground" aria-hidden="true" />
        <h3 id="bank-h" className="text-[13px] font-[650]">From the bank</h3>
        <ChevronDown className="ml-auto size-4 text-muted-foreground transition-transform group-open:rotate-180" aria-hidden="true" />
      </summary>
      <div className="flex flex-col gap-3 rounded-lg border border-border bg-card p-3">
        {description && (
          <pre className="mono max-h-48 overflow-auto whitespace-pre-wrap break-words select-text text-[12.5px] leading-relaxed text-foreground" aria-label="Description from the bank">{description}</pre>
        )}
        <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1.5">
          {rows.map((r) => (
            <div key={r.label} className="contents">
              <dt className="type-meta text-muted-foreground">{r.label}</dt>
              <dd className={r.mono ? "mono type-meta break-words select-text text-foreground" : "type-meta break-words select-text text-foreground"}>{r.value}</dd>
            </div>
          ))}
        </dl>
        {teaching ? (
          <TeachForm d={d} onDone={() => setTeaching(false)} />
        ) : (
          <Button variant="outline" size="sm" className="self-start" onClick={() => setTeaching(true)}>
            <Sparkles aria-hidden="true" />
            This text is a merchant...
          </Button>
        )}
      </div>
    </details>
  );
}

/** Prefills a merchant rule from the raw text. Reuses the merchant API: an existing merchant of that
 *  name gets the pattern added, otherwise a merchant is created with the transaction's category. */
function TeachForm({ d, onDone }: { d: TransactionDetail; onDone: () => void }) {
  const merchants = useMerchantsQuery();
  const create = useCreateMerchant();
  const update = useUpdateMerchant();
  const [name, setName] = useState(d.merchant);
  const [pattern, setPattern] = useState(patternFromRaw(d.bank));
  const [error, setError] = useState<string | null>(null);
  const pending = create.isPending || update.isPending;
  const ready = name.trim() !== "" && pattern.trim() !== "" && !pattern.includes("|");

  const save = async () => {
    setError(null);
    const n = name.trim();
    const p = pattern.trim().toLowerCase();
    try {
      const existing = merchants.data?.find((m) => m.name.toLowerCase() === n.toLowerCase());
      if (existing) {
        const have = existing.patterns.split("|").filter(Boolean);
        if (!have.includes(p)) await update.mutateAsync({ id: existing.id, data: { patterns: [...have, p].join("|") } });
      } else {
        await create.mutateAsync({ name: n, patterns: p, ...(d.category_id ? { default_category_id: d.category_id } : {}) });
      }
      toast.add({ title: `Future lines containing "${p}" will be ${n}`, type: "success", timeout: 5000 });
      onDone();
    } catch (e) {
      setError(e instanceof Error ? e.message : "The rule could not be saved.");
    }
  };

  return (
    <div className="flex flex-col gap-2.5 border-t border-border/60 pt-3">
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="teach-name">Merchant name</Label>
        <Input id="teach-name" value={name} onChange={(e) => setName(e.target.value)} className="bg-card text-base" translate="no" />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor="teach-pattern">When the bank text contains</Label>
        <Input id="teach-pattern" value={pattern} onChange={(e) => setPattern(e.target.value)} className="mono bg-card text-base" />
        <p className="type-meta text-muted-foreground">Capitals do not matter. New imports use this; existing lines keep their name until you change them.</p>
      </div>
      {error && <p role="alert" className="text-[13px] text-destructive">{error}</p>}
      <div className="flex gap-2">
        <Button size="sm" onClick={save} disabled={!ready || pending}>
          {pending && <Spinner aria-hidden="true" />}
          Save rule
        </Button>
        <Button variant="outline" size="sm" onClick={onDone}>Cancel</Button>
      </div>
    </div>
  );
}
