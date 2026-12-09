"use client";

import { Building2, CalendarDays, Check, ChevronDown, Search, Tag, X } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import type { ActivityChip, ChipCounts } from "@/lib/activity";
import { cn } from "@/lib/utils";

const monthFmt = new Intl.DateTimeFormat("en-CH", { month: "long", year: "numeric", timeZone: "UTC" });

/** "November 2026" from YYYY-MM. */
export function monthLabel(month: string): string {
  return monthFmt.format(new Date(`${month}-15T12:00:00Z`));
}

const chipClass = (on: boolean) =>
  cn(
    "relative inline-flex h-10 shrink-0 items-center before:absolute before:inset-x-0 before:-inset-y-0.5 before:content-[''] md:before:hidden gap-1.5 rounded-full border px-3.5 text-[13px] font-semibold whitespace-nowrap outline-none transition-colors duration-120 md:h-8 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
    on ? "border-transparent bg-primary text-primary-foreground" : "border-border bg-card text-foreground hover:bg-muted",
  );

function Count({ n, on }: { n: number; on: boolean }) {
  return <span className={cn("tabular-nums font-medium", on ? "text-primary-foreground/85" : "text-muted-foreground")}>{n}</span>;
}

interface Option { value: string | null; label: string }

function PickChip({ icon: Icon, label, value, options, onChange, name }: {
  icon: React.ComponentType<{ className?: string }>;
  label: string;
  value: string | null;
  options: Option[];
  onChange: (v: string | null) => void;
  name: string;
}) {
  return (
    <Popover>
      <PopoverTrigger className={chipClass(value !== null)} aria-label={`${name}: ${label}`}>
        <Icon className="size-3.5" aria-hidden="true" />
        {label}
        <ChevronDown className="size-3.5" aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent align="start" className="w-56 gap-0.5 p-1.5">
        {options.map((o) => (
          <button
            key={o.value ?? "all"}
            type="button"
            onClick={() => onChange(o.value)}
            className="flex min-h-10 items-center justify-between gap-2 rounded-md px-2.5 text-left text-[13.5px] font-medium outline-none hover:bg-muted focus-visible:bg-muted"
          >
            <span className="truncate">{o.label}</span>
            {o.value === value && <Check className="size-4 text-primary" aria-hidden="true" />}
          </button>
        ))}
      </PopoverContent>
    </Popover>
  );
}

export interface FilterBarProps {
  search: string;
  onSearch: (v: string) => void;
  chip: ActivityChip;
  onChip: (c: ActivityChip) => void;
  counts: ChipCounts;
  accountId: string | null;
  accounts: { id: string; name: string }[];
  onAccount: (id: string | null) => void;
  month: string | null;
  months: string[];
  onMonth: (m: string | null) => void;
  /** Name of the category the list is narrowed to, or null. */
  category?: string | null;
  onClearCategory?: () => void;
}

export function FilterBar(p: FilterBarProps) {
  const chips: { id: ActivityChip; label: string; count?: number }[] = [
    { id: "all", label: "All" },
    { id: "pending", label: "Pending", count: p.counts.pending },
    { id: "review", label: "To review", count: p.counts.review },
    { id: "transfers", label: "Transfers" },
    { id: "uncategorized", label: "No category", count: p.counts.uncategorized },
  ];
  const accountName = p.accounts.find((a) => a.id === p.accountId)?.name;
  return (
    <div className="flex flex-col gap-3">
      <div className="relative">
        <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
        <Input
          type="search"
          value={p.search}
          onChange={(e) => p.onSearch(e.target.value)}
          placeholder="Search merchant, bank text, category or amount…"
          aria-label="Search activity"
          className="pr-10 pl-9 [&::-webkit-search-cancel-button]:hidden"
        />
        {p.search && (
          <button
            type="button"
            onClick={() => p.onSearch("")}
            aria-label="Clear search"
            className="absolute top-1/2 right-1 flex size-10 -translate-y-1/2 items-center justify-center rounded-md text-muted-foreground outline-none hover:text-foreground focus-visible:outline-2 focus-visible:outline-ring"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        )}
      </div>
      <div className="-mx-[18px] flex gap-2 overflow-x-auto px-[18px] pt-0.5 pb-1 md:mx-0 md:flex-wrap md:overflow-visible md:px-0 md:pb-0" role="group" aria-label="Filters">
        {chips.map((c) => {
          const on = p.chip === c.id;
          return (
            <button key={c.id} type="button" aria-pressed={on} onClick={() => p.onChip(c.id)} className={chipClass(on)}>
              {c.label}
              {c.count !== undefined && <Count n={c.count} on={on} />}
            </button>
          );
        })}
        {p.accounts.length > 1 && (
          <PickChip
            icon={Building2}
            name="Account"
            label={accountName ?? "All accounts"}
            value={p.accountId}
            onChange={p.onAccount}
            options={[{ value: null, label: "All accounts" }, ...p.accounts.map((a) => ({ value: a.id, label: a.name }))]}
          />
        )}
        {p.category && (
          <button type="button" onClick={p.onClearCategory} className={chipClass(true)} aria-label={`Category ${p.category}, remove this filter`}>
            <Tag className="size-3.5" aria-hidden="true" />
            {p.category}
            <X className="size-3.5" aria-hidden="true" />
          </button>
        )}
        {p.months.length > 0 && (
          <PickChip
            icon={CalendarDays}
            name="Month"
            label={p.month ? monthLabel(p.month) : "All months"}
            value={p.month}
            onChange={p.onMonth}
            options={[{ value: null, label: "All months" }, ...p.months.map((m) => ({ value: m, label: monthLabel(m) }))]}
          />
        )}
      </div>
    </div>
  );
}
