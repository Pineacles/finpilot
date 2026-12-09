"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronRight, Search, Tag } from "lucide-react";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { ToneDot } from "@/components/fp/card-heading";
import { groupCategories } from "@/lib/categories";
import { toneSlot } from "@/lib/tone";
import type { ToneCategory } from "@/lib/types";
import { cn } from "@/lib/utils";

export interface CategoryPickerProps {
  categories: readonly ToneCategory[];
  value: string | null;
  onChange: (id: string) => void;
  /** Open on mount (the Category swipe action and hover button use this). */
  defaultOpen?: boolean;
  id?: string;
  className?: string;
}

/** The search field and the grouped list of choices: parents are headings, children are the choices.
 *  Shared by the picker in the sheet and the popover on a row. */
export function CategoryChoices({ categories, value, onChoose, focusSearch = false }: {
  categories: readonly ToneCategory[];
  value: string | null;
  onChoose: (id: string) => void;
  /** Keep asking for focus on the search field a moment after mount (inside a sheet that claims it). */
  focusSearch?: boolean;
}) {
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const options = () => [...(listRef.current?.querySelectorAll<HTMLElement>("button[data-choice]") ?? [])];
  // Keyboard: the search field is the first stop. Arrow Down/Up move through the options (Home and End
  // jump), Up from the first returns to the field, Enter in the field picks the first match, and typing
  // on an option goes back to the field so type-ahead keeps working. Enter or Space on an option picks it.
  const onKeyDown = (e: React.KeyboardEvent) => {
    const list = options();
    const at = list.findIndex((el) => el === document.activeElement);
    const focusAt = (i: number) => { e.preventDefault(); list[i]?.focus(); list[i]?.scrollIntoView({ block: "nearest" }); };
    if (e.key === "ArrowDown") focusAt(at < 0 ? 0 : Math.min(list.length - 1, at + 1));
    else if (e.key === "ArrowUp") {
      if (at > 0) focusAt(at - 1);
      else { e.preventDefault(); searchRef.current?.focus(); }
    } else if (e.key === "Home" && at >= 0) focusAt(0);
    else if (e.key === "End" && at >= 0) focusAt(list.length - 1);
    else if (e.key === "Enter" && at < 0 && list[0]) { e.preventDefault(); list[0].click(); }
    else if (at >= 0 && e.key.length === 1 && e.key !== " " && !e.ctrlKey && !e.metaKey && !e.altKey) searchRef.current?.focus();
  };
  useEffect(() => {
    if (!focusSearch) return;
    const timers = [60, 250, 500].map((ms) => window.setTimeout(() => {
      const el = searchRef.current;
      if (el && document.activeElement !== el) el.focus();
    }, ms));
    return () => timers.forEach(window.clearTimeout);
  }, [focusSearch]);
  const byId = useMemo(() => new Map(categories.map((c) => [c.id, c])), [categories]);
  const groups = useMemo(() => {
    const q = query.trim().toLowerCase();
    return groupCategories([...categories])
      .map((g) => ({
        parent: g,
        choices: (g.children.length ? g.children : [g]).filter(
          (c) => !q || c.name.toLowerCase().includes(q) || g.name.toLowerCase().includes(q),
        ),
      }))
      .filter((g) => g.choices.length > 0);
  }, [categories, query]);
  return (
    <div onKeyDown={onKeyDown} className="contents">
      <div className="relative p-1">
        <Search className="pointer-events-none absolute top-1/2 left-3.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
        <Input ref={searchRef} value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search categories…" aria-label="Search categories" className="h-10 pl-8" autoFocus />
      </div>
      <div ref={listRef} role="listbox" aria-label="Categories" className="max-h-[min(320px,50dvh)] overflow-y-auto overscroll-contain">
        {groups.length === 0 && <p className="px-3 py-4 text-center type-meta text-muted-foreground">No category found.</p>}
        {groups.map(({ parent, choices }) => (
          <div key={parent.id} role="group" aria-label={parent.name}>
            {parent.children.length > 0 && <p className="px-2.5 pt-2 pb-1 type-caption text-muted-foreground">{parent.name}</p>}
            {choices.map((c) => {
              const tc = byId.get(c.id);
              return (
                <button
                  key={c.id}
                  type="button"
                  role="option"
                  aria-selected={c.id === value}
                  data-choice=""
                  onClick={() => onChoose(c.id)}
                  className="flex min-h-10 w-full items-center gap-2 rounded-md px-2.5 text-left text-[13.5px] font-medium outline-none hover:bg-muted focus-visible:bg-muted"
                >
                  <ToneDot tone={toneSlot(tc?.color_index ?? -1)} />
                  <span className="flex-1 truncate">{c.name}</span>
                  {c.id === value && <Check className="size-4 text-primary" aria-hidden="true" />}
                </button>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
}

/** Searchable category list in a popover. */
export function CategoryPicker({ categories, value, onChange, defaultOpen = false, id, className }: CategoryPickerProps) {
  const [open, setOpen] = useState(defaultOpen);
  const current = value ? categories.find((c) => c.id === value) : undefined;
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger
        id={id}
        className={cn(
          "flex h-[46px] w-full items-center gap-2 rounded-lg border border-input bg-card px-3 text-left text-[14px] outline-none transition-colors hover:bg-muted focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/25 md:h-10",
          className,
        )}
      >
        {current ? <ToneDot tone={toneSlot(current.color_index ?? -1)} /> : <Tag className="size-4 text-muted-foreground" aria-hidden="true" />}
        <span className={cn("flex-1 truncate", !current && "text-muted-foreground")}>{current?.name ?? "Choose a category"}</span>
        <ChevronRight className="size-4 text-muted-foreground" aria-hidden="true" />
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[min(320px,calc(100vw-32px))] gap-1 p-1.5">
        {open && <CategoryChoices categories={categories} value={value} focusSearch={defaultOpen} onChoose={(cid) => { onChange(cid); setOpen(false); }} />}
      </PopoverContent>
    </Popover>
  );
}
