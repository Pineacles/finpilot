"use client";

import { useMemo, useState } from "react";
import { Check, Eye, Pencil, Plus, Store, Trash2, X } from "lucide-react";
import {
  AlertDialog, AlertDialogAction, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { toast } from "@/components/ui/toast";
import { CardHeading, ToneDot } from "@/components/fp/card-heading";
import { EmptyState } from "@/components/fp/empty-state";
import { ErrorState, LoadingBlock } from "@/components/fp/states";
import { Field, selectClass } from "@/components/settings/fields";
import { groupCategories } from "@/lib/categories";
import { toneSlot } from "@/lib/tone";
import type { MerchantRule } from "@/lib/api";
import {
  useMerchantsQuery, useCreateMerchant, useUpdateMerchant, useDeleteMerchant, usePreviewMerchant,
} from "@/hooks/queries";
import { broadWarning, describePattern } from "@/lib/rule-preview";
import { useToneCategoriesQuery } from "@/hooks/use-screen-data";
import type { ToneCategory } from "@/lib/types";

const emptyForm = { name: "", patterns: "", default_category_id: "" };

function CategoryOptions({ categories }: { categories: ToneCategory[] }) {
  const groups = groupCategories(categories);
  return (
    <>
      <option value="">No default category</option>
      {groups.map((g) => (
        <optgroup key={g.id} label={g.name}>
          <option value={g.id}>{g.name}</option>
          {g.children.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </optgroup>
      ))}
    </>
  );
}

export default function MerchantsPage() {
  const merchants = useMerchantsQuery();
  const categoriesQuery = useToneCategoriesQuery();
  const create = useCreateMerchant();
  const update = useUpdateMerchant();
  const remove = useDeleteMerchant();
  const preview = usePreviewMerchant();
  const categories = useMemo(() => categoriesQuery.data ?? [], [categoriesQuery.data]);
  const byId = useMemo(() => new Map(categories.map((c) => [c.id, c])), [categories]);

  const [form, setForm] = useState(emptyForm);
  const [formError, setFormError] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [edit, setEdit] = useState(emptyForm);
  const [deleting, setDeleting] = useState<MerchantRule | null>(null);

  const runPreview = async () => {
    setFormError("");
    if (!form.patterns.trim()) { setFormError("Type at least one pattern to preview."); return; }
    try {
      await preview.mutateAsync({ patterns: form.patterns.trim(), default_category_id: form.default_category_id || undefined });
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "The preview could not be loaded.");
    }
  };

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setFormError("");
    if (!form.name.trim() || !form.patterns.trim()) { setFormError("A name and at least one pattern are needed."); return; }
    try {
      await create.mutateAsync({ name: form.name.trim(), patterns: form.patterns.trim(), default_category_id: form.default_category_id || undefined });
      setForm(emptyForm);
      toast.add({ title: "Rule added", type: "success", timeout: 3000 });
    } catch (err) {
      setFormError(err instanceof Error ? err.message : "The rule could not be added.");
    }
  };

  const saveEdit = async (id: string) => {
    try {
      await update.mutateAsync({ id, data: { name: edit.name, patterns: edit.patterns, default_category_id: edit.default_category_id || undefined } });
      setEditingId(null);
    } catch (err) {
      toast.add({ title: "Could not save the rule", description: err instanceof Error ? err.message : undefined, type: "error" });
    }
  };

  const confirmDelete = async () => {
    const m = deleting;
    setDeleting(null);
    if (!m) return;
    try {
      await remove.mutateAsync(m.id);
      toast.add({ title: `Rule for ${m.name} deleted`, type: "success", timeout: 3000 });
    } catch (err) {
      toast.add({ title: "Could not delete the rule", description: err instanceof Error ? err.message : undefined, type: "error" });
    }
  };

  const list = merchants.data ?? [];

  return (
    <div className="flex max-w-[860px] flex-col gap-4">
      <p className="type-body text-muted-foreground">
        When a transaction&apos;s merchant matches one of a rule&apos;s patterns, it gets the rule&apos;s category on import. A pattern names one merchant, never a way of paying such as TWINT or Kartenzahlung.
      </p>

      <Card>
        <CardHeading icon={Plus} title="New rule" description="Separate patterns with a pipe, for example netflix|nflx. Preview shows what a pattern would catch before you save." />
        <CardContent>
          <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
            <Field label="Merchant name">{(p) => <Input {...p} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Netflix" />}</Field>
            <Field label="Patterns">{(p) => <Input {...p} value={form.patterns} onChange={(e) => setForm({ ...form, patterns: e.target.value })} placeholder="netflix|nflx" className="font-mono" />}</Field>
            <Field label="Default category" className="sm:col-span-2">
              {(p) => (
                <select {...p} className={selectClass} value={form.default_category_id} onChange={(e) => setForm({ ...form, default_category_id: e.target.value })}>
                  <CategoryOptions categories={categories} />
                </select>
              )}
            </Field>
            {formError && <p role="alert" className="text-[13px] text-loss sm:col-span-2">{formError}</p>}
            {preview.data && (
              <div className="rounded-lg border border-border p-3 sm:col-span-2" aria-live="polite">
                <p className="type-meta mb-2 text-muted-foreground">What these patterns would catch among your old transactions. {preview.data.note}</p>
                <ul className="flex flex-col gap-2">
                  {preview.data.items.map((p) => (
                    <li key={p.pattern} className="text-[13px]">
                      <span className="font-mono font-[600]">{p.pattern}</span>
                      <span className={p.allowed ? "text-muted-foreground" : "text-loss"}>{`: ${describePattern(p)}`}</span>
                      {broadWarning(p) && <span className="block text-loss">{broadWarning(p)}</span>}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            <div className="flex flex-wrap gap-2 sm:col-span-2">
              <Button type="button" variant="outline" disabled={preview.isPending} onClick={() => void runPreview()}>
                <Eye data-icon="inline-start" aria-hidden="true" />{preview.isPending ? "Checking…" : "Preview"}
              </Button>
              <Button type="submit" disabled={create.isPending}>{create.isPending ? "Adding…" : "Add rule"}</Button>
            </div>
          </form>
        </CardContent>
      </Card>

      <Card>
        <CardHeading icon={Store} title="All rules" description={list.length ? `${list.length} rules` : undefined} />
        <CardContent>
          {merchants.isError ? (
            <ErrorState title="Rules could not be loaded" message="Check your connection and try again." onRetry={() => void merchants.refetch()} />
          ) : merchants.isPending ? (
            <LoadingBlock><Skeleton className="h-48" /></LoadingBlock>
          ) : list.length === 0 ? (
            <EmptyState icon={Store} title="No rules yet" description="Add one above, or change a transaction's category and apply it to all of that merchant." />
          ) : (
            <ul className="flex flex-col divide-y divide-border">
              {list.map((m) => {
                const cat = m.default_category_id ? byId.get(m.default_category_id) : undefined;
                if (editingId === m.id) {
                  return (
                    <li key={m.id} className="grid gap-3 py-3 first:pt-0 last:pb-0 sm:grid-cols-2">
                      <Field label="Merchant name">{(p) => <Input {...p} value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} autoFocus />}</Field>
                      <Field label="Patterns">{(p) => <Input {...p} value={edit.patterns} onChange={(e) => setEdit({ ...edit, patterns: e.target.value })} className="font-mono" />}</Field>
                      <Field label="Default category" className="sm:col-span-2">
                        {(p) => (
                          <select {...p} className={selectClass} value={edit.default_category_id} onChange={(e) => setEdit({ ...edit, default_category_id: e.target.value })}>
                            <CategoryOptions categories={categories} />
                          </select>
                        )}
                      </Field>
                      <div className="flex gap-2 sm:col-span-2">
                        <Button size="sm" disabled={update.isPending} onClick={() => void saveEdit(m.id)}><Check data-icon="inline-start" aria-hidden="true" />Save</Button>
                        <Button size="sm" variant="outline" onClick={() => setEditingId(null)}><X data-icon="inline-start" aria-hidden="true" />Cancel</Button>
                      </div>
                    </li>
                  );
                }
                return (
                  <li key={m.id} className="flex items-center gap-3 py-2.5 first:pt-0 last:pb-0">
                    <div className="min-w-0 flex-1">
                      <p className="flex items-center gap-2 text-[14px] font-[600]">
                        <span className="truncate">{m.name}</span>
                        {m.is_system && <Badge variant="secondary">System</Badge>}
                      </p>
                      <p className="truncate font-mono type-meta text-muted-foreground">{m.patterns}</p>
                      <p className="mt-0.5 flex items-center gap-1.5 type-meta text-muted-foreground">
                        {cat ? <><ToneDot tone={toneSlot(cat.color_index ?? -1)} />{cat.name}</> : m.category_name ?? "No default category"}
                      </p>
                    </div>
                    <Button variant="ghost" size="icon" aria-label={`Edit the rule for ${m.name}`} onClick={() => { setEditingId(m.id); setEdit({ name: m.name, patterns: m.patterns, default_category_id: m.default_category_id ?? "" }); }}>
                      <Pencil aria-hidden="true" />
                    </Button>
                    <Button variant="ghost" size="icon" aria-label={`Delete the rule for ${m.name}`} onClick={() => setDeleting(m)}>
                      <Trash2 aria-hidden="true" />
                    </Button>
                  </li>
                );
              })}
            </ul>
          )}
        </CardContent>
      </Card>

      <AlertDialog open={deleting !== null} onOpenChange={(o) => { if (!o) setDeleting(null); }}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete the rule for {deleting?.name}?</AlertDialogTitle>
            <AlertDialogDescription>Future imports no longer categorize this merchant through this rule. Past transactions stay as they are.</AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Keep it</AlertDialogCancel>
            <AlertDialogAction variant="destructive" onClick={() => void confirmDelete()}>Delete rule</AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
