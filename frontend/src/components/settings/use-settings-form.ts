"use client";

import { useState } from "react";
import { toast } from "@/components/ui/toast";
import { useSettingsQuery } from "@/hooks/queries";
import { useSaveSettings } from "@/hooks/use-settings-data";
import { SECRET_MASK } from "@/components/settings/fields";

/** Edits over the stored values of a few setting keys. Secrets come back masked: `isSet` says
 *  whether one is stored and an edit of "" means "keep it". */
export function useSettingsForm(keys: readonly string[], saved = "Saved") {
  const query = useSettingsQuery();
  const mutation = useSaveSettings();
  const [edits, setEdits] = useState<Record<string, string>>({});
  const stored = query.data?.settings ?? {};

  const shown = (k: string) => (stored[k] === SECRET_MASK ? "" : stored[k] ?? "");
  const value = (k: string) => edits[k] ?? shown(k);
  const isSet = (k: string) => (stored[k] ?? "") !== "";
  const set = (k: string, v: string) => setEdits((e) => ({ ...e, [k]: v }));
  const dirty = keys.some((k) => edits[k] !== undefined && edits[k] !== shown(k));

  const save = async (): Promise<boolean> => {
    const body: Record<string, string> = {};
    for (const k of keys) if (edits[k] !== undefined) body[k] = edits[k];
    try {
      await mutation.mutateAsync(body);
      setEdits((e) => {
        const next = { ...e };
        for (const k of keys) delete next[k];
        return next;
      });
      toast.add({ title: saved, type: "success", timeout: 3000 });
      return true;
    } catch (err) {
      toast.add({ title: "Could not save", description: err instanceof Error ? err.message : undefined, type: "error" });
      return false;
    }
  };

  return { query, value, isSet, set, dirty, save, saving: mutation.isPending, loading: query.isPending, failed: query.isError };
}
