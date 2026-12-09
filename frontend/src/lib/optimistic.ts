// Optimistic writes for the transaction list. Pure functions over the cached activity array plus
// handler factories that take a QueryClient, so node --test can run optimistic.test.mjs with a real
// QueryClient and no React. No non-erasable TypeScript, relative imports with extensions.

import type { QueryClient } from "@tanstack/react-query";
import type { ActivityItem, ToneCategory } from "./types.ts";

export const ACTIVITY_KEY = ["transactions", "activity"] as const;
export const TONE_KEY = ["categories", "tone"] as const;
const detailKey = (id: string) => ["transactions", "detail", id] as const;

/** Tells the user a write failed and was undone. The hooks pass the toast; tests pass a spy. */
export type Notify = (title: string, description: string) => void;

export function errorMessage(e: unknown, fallback: string): string {
  return e instanceof Error && e.message ? e.message : fallback;
}

// ---- Pure list helpers: each returns the same array when nothing changes ---------------------

export function patchRow(items: readonly ActivityItem[], id: string, patch: Partial<ActivityItem>): ActivityItem[] {
  let hit = false;
  const next = items.map((t) => {
    if (t.id !== id) return t;
    hit = true;
    return { ...t, ...patch };
  });
  return hit ? next : (items as ActivityItem[]);
}

export function removeRows(items: readonly ActivityItem[], ids: ReadonlySet<string>): ActivityItem[] {
  if (!items.some((t) => ids.has(t.id))) return items as ActivityItem[];
  return items.filter((t) => !ids.has(t.id));
}

/** Puts a row back in date order (newest first, as the API returns them); no-op if it is there. */
export function insertRow(items: readonly ActivityItem[], row: ActivityItem): ActivityItem[] {
  if (items.some((t) => t.id === row.id)) return items as ActivityItem[];
  const at = items.findIndex((t) => t.date <= row.date);
  if (at < 0) return [...items, row];
  return [...items.slice(0, at), row, ...items.slice(at)];
}

/** The fields of a row that carry its category, from the tone category list. */
export function categoryPatch(categories: readonly ToneCategory[] | undefined, id: string): Partial<ActivityItem> | null {
  const c = categories?.find((x) => x.id === id);
  if (!c) return null;
  const parent = c.parent_id ? categories?.find((x) => x.id === c.parent_id) : undefined;
  return { category_id: c.id, category_name: c.name, parent_category_name: parent?.name ?? null };
}

// Rows removed by an optimistic delete, kept so Undo can put them back without a refetch.
const stash = new Map<string, ActivityItem>();
export const deletedStash = stash;

// ---- Invalidation ---------------------------------------------------------------------------

/** What a money change moves, without the 2000-row activity list or the per-id detail queries:
 *  the optimistic patch already did those. Refetches only what is on screen, in the background. */
export function invalidateAggregates(qc: QueryClient) {
  qc.invalidateQueries({
    queryKey: ["transactions"],
    predicate: (q) => q.queryKey[1] !== "activity" && q.queryKey[1] !== "detail",
  });
  for (const key of [["overview"], ["month-summary"], ["review"], ["spending-by-month"], ["budgets"], ["net-worth"]]) {
    qc.invalidateQueries({ queryKey: key });
  }
}

// ---- Save (category, notes) -----------------------------------------------------------------

export interface SaveInput { id: string; category_id?: string; notes?: string; apply_category_to_all?: boolean }
interface SaveContext { before: Partial<ActivityItem> | null; applied: Partial<ActivityItem> }

export function saveHandlers(qc: QueryClient, notify: Notify) {
  return {
    async onMutate(input: SaveInput): Promise<SaveContext> {
      await qc.cancelQueries({ queryKey: ACTIVITY_KEY });
      const applied: Partial<ActivityItem> = {};
      if (input.category_id) {
        Object.assign(applied, categoryPatch(qc.getQueryData<ToneCategory[]>(TONE_KEY), input.category_id) ?? { category_id: input.category_id });
        applied.needs_review = false;
      }
      if (input.notes !== undefined) applied.notes = input.notes || null;
      const row = qc.getQueryData<ActivityItem[]>(ACTIVITY_KEY)?.find((t) => t.id === input.id);
      let before: Partial<ActivityItem> | null = null;
      if (row) {
        before = {};
        for (const k of Object.keys(applied) as (keyof ActivityItem)[]) (before as Record<string, unknown>)[k] = row[k];
      }
      qc.setQueryData<ActivityItem[]>(ACTIVITY_KEY, (items) => (items ? patchRow(items, input.id, applied) : items));
      qc.setQueryData<ActivityItem>(detailKey(input.id), (d) => (d ? { ...d, ...applied } : d));
      return { before, applied };
    },
    onError(error: unknown, input: SaveInput, ctx: SaveContext | undefined) {
      if (ctx?.before) {
        qc.setQueryData<ActivityItem[]>(ACTIVITY_KEY, (items) => (items ? patchRow(items, input.id, ctx.before as Partial<ActivityItem>) : items));
        qc.setQueryData<ActivityItem>(detailKey(input.id), (d) => (d ? { ...d, ...ctx.before } : d));
      }
      notify("The change was not saved", errorMessage(error, "Your edit was undone. Try again."));
    },
    onSettled(_data: unknown, _error: unknown, input: SaveInput) {
      invalidateAggregates(qc);
      qc.invalidateQueries({ queryKey: detailKey(input.id) });
      // "Apply to all from this merchant" changes rows we cannot name here: reconcile quietly.
      if (input.apply_category_to_all && input.category_id) qc.invalidateQueries({ queryKey: ACTIVITY_KEY });
    },
  };
}

// ---- Delete and bulk delete -----------------------------------------------------------------

interface DeleteContext { removed: ActivityItem[] }

function removeFromCache(qc: QueryClient, ids: string[]): DeleteContext {
  const set = new Set(ids);
  const removed = (qc.getQueryData<ActivityItem[]>(ACTIVITY_KEY) ?? []).filter((t) => set.has(t.id));
  for (const row of removed) stash.set(row.id, row);
  qc.setQueryData<ActivityItem[]>(ACTIVITY_KEY, (items) => (items ? removeRows(items, set) : items));
  return { removed };
}

export function deleteHandlers(qc: QueryClient, notify: Notify, noun = "transaction") {
  return {
    async onMutate(input: string | string[]): Promise<DeleteContext> {
      await qc.cancelQueries({ queryKey: ACTIVITY_KEY });
      return removeFromCache(qc, Array.isArray(input) ? input : [input]);
    },
    onError(error: unknown, _input: unknown, ctx: DeleteContext | undefined) {
      for (const row of ctx?.removed ?? []) {
        stash.delete(row.id);
        qc.setQueryData<ActivityItem[]>(ACTIVITY_KEY, (items) => (items ? insertRow(items, row) : items));
      }
      notify(`The ${noun}${(ctx?.removed.length ?? 1) === 1 ? " was" : "s were"} not deleted`, errorMessage(error, "It is back in the list. Try again."));
    },
    onSettled() {
      invalidateAggregates(qc);
    },
  };
}

// ---- Restore --------------------------------------------------------------------------------

interface RestoreContext { reinserted: boolean }

export function restoreHandlers(qc: QueryClient, notify: Notify) {
  return {
    async onMutate(input: { id: string }): Promise<RestoreContext> {
      await qc.cancelQueries({ queryKey: ACTIVITY_KEY });
      const row = stash.get(input.id);
      if (!row) return { reinserted: false };
      qc.setQueryData<ActivityItem[]>(ACTIVITY_KEY, (items) => (items ? insertRow(items, row) : items));
      return { reinserted: true };
    },
    onError(error: unknown, input: { id: string }, ctx: RestoreContext | undefined) {
      if (ctx?.reinserted) qc.setQueryData<ActivityItem[]>(ACTIVITY_KEY, (items) => (items ? removeRows(items, new Set([input.id])) : items));
      notify("The transaction was not restored", errorMessage(error, "Find it in Review under recently deleted."));
    },
    onSettled(_data: unknown, error: unknown, input: { id: string }, ctx: RestoreContext | undefined) {
      if (!error) stash.delete(input.id);
      invalidateAggregates(qc);
      // A row we never had in hand (page reloaded since the delete) needs the list itself.
      if (!ctx?.reinserted) qc.invalidateQueries({ queryKey: ACTIVITY_KEY });
    },
  };
}

// ---- Split ----------------------------------------------------------------------------------

interface SplitInput { id: string; parts: { category_id: string; amount: number }[] | null }

export function splitHandlers(qc: QueryClient, notify: Notify) {
  return {
    async onMutate(input: SplitInput): Promise<{ before: number | undefined; had: boolean }> {
      await qc.cancelQueries({ queryKey: ACTIVITY_KEY });
      const row = qc.getQueryData<ActivityItem[]>(ACTIVITY_KEY)?.find((t) => t.id === input.id);
      qc.setQueryData<ActivityItem[]>(ACTIVITY_KEY, (items) => (items ? patchRow(items, input.id, { split_count: input.parts ? input.parts.length : 0 }) : items));
      return { before: row?.split_count, had: !!row };
    },
    onError(error: unknown, input: SplitInput, ctx: { before: number | undefined; had: boolean } | undefined) {
      if (ctx?.had) qc.setQueryData<ActivityItem[]>(ACTIVITY_KEY, (items) => (items ? patchRow(items, input.id, { split_count: ctx.before }) : items));
      notify(input.parts ? "The split was not saved" : "The split was not removed", errorMessage(error, "Your edit was undone. Try again."));
    },
    onSettled(_data: unknown, _error: unknown, input: SplitInput) {
      invalidateAggregates(qc);
      qc.invalidateQueries({ queryKey: detailKey(input.id) });
    },
  };
}
