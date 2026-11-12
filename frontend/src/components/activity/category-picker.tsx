"use client";

import { useMemo, useState } from "react";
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

/** Searchable category list in a popover: parents are headings, children are the choices. */
export function CategoryPicker({ categories, value, onChange, defaultOpen = false, id, className }: CategoryPickerProps) {
  const [open, setOpen] = useState(defaultOpen);
  const [query, setQuery] = useState("");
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
  const current = value ? byId.get(value) : undefined;

  return (
    <Popover open={open} onOpenChange={(o) => { setOpen(o); if (!o) setQuery(""); }}>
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
        <div className="relative p-1">
          <Search className="pointer-events-none absolute top-1/2 left-3.5 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden="true" />
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search categories…" aria-label="Search categories" className="h-10 pl-8" autoFocus />
        </div>
        <div className="max-h-[min(320px,50dvh)] overflow-y-auto overscroll-contain">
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
                    onClick={() => { onChange(c.id); setOpen(false); }}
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
      </PopoverContent>
    </Popover>
  );
}
