"use client";

import { useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Plus, Tag } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";
import { CardHeading } from "@/components/fp/card-heading";
import { CategoryLink } from "@/components/fp/category-link";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { ColorPicker } from "@/components/settings/color-picker";
import { Field, selectClass } from "@/components/settings/fields";
import { api } from "@/lib/api";
import { groupCategories } from "@/lib/categories";
import { useSetCategoryColor } from "@/hooks/use-settings-data";
import { useToneCategoriesQuery } from "@/hooks/use-screen-data";
import type { ToneCategory } from "@/lib/types";

function AddCategory({ parents }: { parents: ToneCategory[] }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [type, setType] = useState("expense");
  const [parent, setParent] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!name.trim()) return;
    setBusy(true);
    try {
      await api.createCategory({ name: name.trim(), type, parent_id: parent || undefined });
      setName(""); setParent("");
      await qc.invalidateQueries({ queryKey: ["categories"] });
      toast.add({ title: "Category added", type: "success", timeout: 3000 });
    } catch (err) {
      toast.add({ title: "Could not add the category", description: err instanceof Error ? err.message : undefined, type: "error" });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeading icon={Plus} title="Add a category" description="A sub-category takes its parent's place in charts, with its own colour." />
      <CardContent>
        <form onSubmit={submit} className="grid gap-4 sm:grid-cols-[1.4fr_1fr_1fr_auto] sm:items-end">
          <Field label="Name">{(p) => <Input {...p} value={name} onChange={(e) => setName(e.target.value)} placeholder="Gym" maxLength={100} required />}</Field>
          <Field label="Type">
            {(p) => (
              <select {...p} className={selectClass} value={type} onChange={(e) => setType(e.target.value)}>
                <option value="expense">Expense</option>
                <option value="income">Income</option>
                <option value="transfer">Transfer</option>
              </select>
            )}
          </Field>
          <Field label="Parent">
            {(p) => (
              <select {...p} className={selectClass} value={parent} onChange={(e) => setParent(e.target.value)}>
                <option value="">None, top level</option>
                {parents.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
              </select>
            )}
          </Field>
          <Button type="submit" disabled={busy || !name.trim()}>Add</Button>
        </form>
      </CardContent>
    </Card>
  );
}

function Row({ cat, child }: { cat: ToneCategory; child?: boolean }) {
  const setColor = useSetCategoryColor();
  return (
    <div className={child ? "flex items-center gap-1 py-0.5 pl-6" : "flex items-center gap-1 py-1"}>
      <ColorPicker
        name={cat.name}
        value={cat.color_index}
        disabled={setColor.isPending}
        onPick={(i) =>
          setColor.mutate(
            { id: cat.id, colorIndex: i },
            { onError: (err) => toast.add({ title: "Could not change the colour", description: err.message, type: "error" }) },
          )
        }
      />
      <span className={child ? "min-w-0 flex-1 truncate text-[14px]" : "min-w-0 flex-1 truncate text-[14.5px] font-[600]"}><CategoryLink categoryId={cat.id} title={`Open ${cat.name}`}>{cat.name}</CategoryLink></span>
      {!child && <Badge variant="secondary" className="capitalize">{cat.type}</Badge>}
    </div>
  );
}

export default function CategoriesPage() {
  const query = useToneCategoriesQuery();
  const categories = useMemo(() => query.data ?? [], [query.data]);
  const groups = useMemo(() => groupCategories(categories) as Array<ToneCategory & { children: ToneCategory[] }>, [categories]);
  const byId = useMemo(() => new Map(categories.map((c) => [c.id, c])), [categories]);

  return (
    <div className="flex max-w-[860px] flex-col gap-4">
      <p className="type-body text-muted-foreground">Categories group your spending. Each one keeps one of six colours on every chart and list.</p>
      <AddCategory parents={groups} />
      <Card>
        <CardHeading icon={Tag} title="All categories" description={categories.length ? `${categories.length} categories` : undefined} />
        <CardContent>
          {query.isError ? (
            <ErrorState title="Categories could not be loaded" message="Check your connection and try again." onRetry={() => void query.refetch()} />
          ) : query.isPending ? (
            <LoadingBlock><Skeleton className="h-48" /></LoadingBlock>
          ) : groups.length === 0 ? (
            <EmptyState icon={Tag} title="No categories yet" description="Add your first category above." />
          ) : (
            <div className="flex flex-col divide-y divide-border">
              {groups.map((g) => (
                <div key={g.id} className="py-2 first:pt-0 last:pb-0">
                  <Row cat={byId.get(g.id) ?? g} />
                  {g.children.map((k) => <Row key={k.id} cat={byId.get(k.id) ?? (k as ToneCategory)} child />)}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
