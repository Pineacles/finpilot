"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, GitMerge, Pencil, Scissors, Search, Tag } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";
import { EmptyState } from "@/components/fp/empty-state";
import { Refreshing } from "@/components/fp/refreshing";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { NameActions, type NameMode } from "@/components/names/name-actions";
import { selectClass } from "@/components/settings/fields";
import { useNamesMutation, useNamesQuery } from "@/hooks/use-names";
import { useToneCategoriesQuery } from "@/hooks/use-screen-data";
import { amount } from "@/lib/format";
import { groupCategories } from "@/lib/categories";
import { howLabel, nameKeyAction, progressLine, spanLabel } from "@/lib/names";
import { namesApi, type NameRow, type NamesShow } from "@/lib/names-api";
import { cn } from "@/lib/utils";

const SHOWS: { value: NamesShow; label: string }[] = [
  { value: "unchecked", label: "To check" },
  { value: "loose", label: "Loose guesses" },
  { value: "uncategorised", label: "No category" },
  { value: "all", label: "All" },
];

/** One row per shop: what the bank wrote, the name and category Finpilot chose, and how sure it was.
 *  The owner fixes a shop once and every line follows. */
export function NamesScreen() {
  const [show, setShow] = useState<NamesShow>("unchecked");
  const [categoryId, setCategoryId] = useState("");
  const [searchText, setSearchText] = useState("");
  const [search, setSearch] = useState("");
  useEffect(() => { const t = setTimeout(() => setSearch(searchText), 300); return () => clearTimeout(t); }, [searchText]);

  const q = useNamesQuery({ show, category_id: categoryId || undefined, search: search || undefined });
  const categories = useToneCategoriesQuery();
  const groups = useMemo(() => groupCategories(categories.data ?? []), [categories.data]);
  const check = useNamesMutation((v: { keys: string[]; checked: boolean }) => namesApi.check(v.keys, v.checked));
  const rows = useMemo(() => q.data?.rows ?? [], [q.data]);

  const [selected, setSelected] = useState(0);
  const [action, setAction] = useState<{ key: string; mode: NameMode } | null>(null);
  const sel = Math.min(selected, Math.max(rows.length - 1, 0));
  const current = rows[sel];
  const actionRow = action ? rows.find((r) => r.key === action.key) ?? null : null;
  const listRef = useRef<HTMLUListElement>(null);

  const markChecked = (r: NameRow) =>
    check.mutate({ keys: [r.key], checked: !r.checked }, {
      onSuccess: () => { if (!r.checked) toast.add({ title: `${r.merchant || r.examples[0]} checked`, type: "success", timeout: 2500 }); },
    });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (action) return;
      const a = nameKeyAction({ key: e.key, ctrlKey: e.ctrlKey, metaKey: e.metaKey, altKey: e.altKey, target: e.target as HTMLElement | null });
      if (!a || !current) return;
      e.preventDefault();
      if (a === "next") setSelected(Math.min(sel + 1, rows.length - 1));
      else if (a === "prev") setSelected(Math.max(sel - 1, 0));
      else if (a === "check") markChecked(current);
      else setAction({ key: current.key, mode: a });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-row="${sel}"]`)?.scrollIntoView({ block: "nearest" });
  }, [sel]);

  const p = q.data?.progress;
  return (
    <div className="flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        <p className="type-body font-semibold" aria-live="polite">{p ? progressLine(p) : "Loading names"}</p>
        {p && (
          <div className="h-2 overflow-hidden rounded-full bg-muted" role="img" aria-label={progressLine(p)}>
            <div className="h-full rounded-full bg-primary" style={{ width: `${Math.round(p.money_share_checked * 100)}%` }} />
          </div>
        )}
        <p className="type-meta text-muted-foreground">
          {p ? `${p.loose} unchecked ${p.loose === 1 ? "name is a loose guess" : "names are loose guesses"}. ` : ""}
          Keys: J and K move, E renames, C changes the category, M merges, Enter marks checked.
        </p>
      </div>

      <div className="flex flex-col gap-2 md:flex-row md:items-center">
        <SegmentedControl<NamesShow> aria-label="Show" value={show} onValueChange={(v) => { setShow(v); setSelected(0); }} options={SHOWS} className="max-w-full overflow-x-auto" />
        <div className="relative md:ml-auto md:w-72">
          <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input type="search" value={searchText} onChange={(e) => setSearchText(e.target.value)} placeholder="Search bank text or name…" aria-label="Search names" className="pl-9" />
        </div>
        <select aria-label="Category" value={categoryId} onChange={(e) => { setCategoryId(e.target.value); setSelected(0); }} className={cn(selectClass, "md:w-48")}>
          <option value="">Any category</option>
          {groups.map((g) => (
            <optgroup key={g.id} label={g.name}>
              <option value={g.id}>{g.name}</option>
              {g.children.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </optgroup>
          ))}
        </select>
      </div>

      {q.isError ? (
        <ErrorState title="The names could not be loaded" onRetry={() => q.refetch()} />
      ) : !q.data ? (
        <LoadingBlock className="flex flex-col gap-3"><Skeleton className="h-28 w-full" /><Skeleton className="h-28 w-full" /><Skeleton className="h-28 w-full" /></LoadingBlock>
      ) : rows.length === 0 ? (
        <EmptyState icon={Check} title={show === "unchecked" ? "Every name is checked" : "No names match"} description={show === "unchecked" ? "New names appear here after the next import." : "Try another filter."} />
      ) : (
        <Refreshing active={q.isPlaceholderData}>
          <ul ref={listRef} className="flex flex-col gap-3">
            {rows.map((r, i) => (
              <NameCard key={r.key} row={r} index={i} selected={i === sel} onSelect={() => setSelected(i)} onAction={(mode) => setAction({ key: r.key, mode })} onCheck={() => markChecked(r)} />
            ))}
          </ul>
        </Refreshing>
      )}
      {q.data && q.data.total > rows.length && <p className="type-meta text-muted-foreground">Showing the first {rows.length} of {q.data.total} names. Checking some brings the next ones up.</p>}

      <NameActions row={actionRow} mode={action?.mode ?? null} others={rows} onClose={() => setAction(null)} />
    </div>
  );
}

function NameCard({ row, index, selected, onSelect, onAction, onCheck }: {
  row: NameRow; index: number; selected: boolean; onSelect: () => void; onAction: (m: NameMode) => void; onCheck: () => void;
}) {
  const [open, setOpen] = useState(false);
  const shown = open ? row.examples : row.examples.slice(0, 2);
  return (
    <li data-row={index}>
      <Card className={cn("flex flex-col gap-3 p-4 transition-colors", selected && "ring-2 ring-ring", row.checked && "opacity-70")} onClick={onSelect}>
        <div className="flex items-start gap-3">
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <span className="truncate text-[15px] font-[620]" translate="no">{row.merchant || "No name"}</span>
              <span className={cn("rounded-full px-2 py-0.5 text-[11.5px] font-medium", row.loose ? "bg-pending/20 text-foreground" : "bg-muted text-muted-foreground")}>{howLabel(row.how)}</span>
              {row.set_by_you > 0 && <span className="type-meta text-muted-foreground">{row.set_by_you} set by you</span>}
            </div>
            <span className="type-meta text-muted-foreground">{row.category_name ?? "No category"}</span>
          </div>
          <div className="flex shrink-0 flex-col items-end">
            <span className="font-semibold tabular-nums">{amount(row.total)}</span>
            <span className="type-meta text-muted-foreground">{row.count} {row.count === 1 ? "line" : "lines"}</span>
          </div>
        </div>
        <ul className="flex flex-col gap-1" aria-label="Bank texts">
          {shown.map((e) => <li key={e} className="mono truncate text-[12px] text-muted-foreground" title={e}>{e}</li>)}
          {row.more_examples > 0 && !open && (
            <li><button type="button" className="type-meta inline-flex items-center gap-1 text-primary" onClick={() => setOpen(true)}>{row.more_examples + Math.max(row.examples.length - 2, 0)} more <ChevronDown className="size-3.5" aria-hidden="true" /></button></li>
          )}
        </ul>
        <p className="type-meta text-muted-foreground">{spanLabel(row.first_date, row.last_date)}</p>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="outline" onClick={() => onAction("rename")}><Pencil aria-hidden="true" />Rename</Button>
          <Button size="sm" variant="outline" onClick={() => onAction("category")}><Tag aria-hidden="true" />Category</Button>
          <Button size="sm" variant="outline" onClick={() => onAction("merge")}><GitMerge aria-hidden="true" />Merge</Button>
          {row.count > 1 && <Button size="sm" variant="outline" onClick={() => onAction("split")}><Scissors aria-hidden="true" />Split</Button>}
          <Button size="sm" variant={row.checked ? "outline" : "default"} className="ml-auto" onClick={onCheck}><Check aria-hidden="true" />{row.checked ? "Unmark" : "Checked"}</Button>
        </div>
      </Card>
    </li>
  );
}
