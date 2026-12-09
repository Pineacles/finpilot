"use client";

import { useCallback } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import type { ActivityChip } from "@/lib/activity";

const CHIPS: readonly ActivityChip[] = ["all", "pending", "review", "transfers", "uncategorized"];

export interface ActivityParams {
  chip: ActivityChip;
  search: string;
  accountId: string | null;
  month: string | null;
  /** One category (from the overview's spending card). */
  categoryId: string | null;
  /** With a category: its sub-categories too. */
  includeChildren: boolean;
  /** One merchant by exact name, over a period, spending only (from the merchants view). */
  merchant: string | null;
  fromMonth: string | null;
  toMonth: string | null;
  spendingOnly: boolean;
  tx: string | null;
  view: "detail" | "split";
  focusCategory: boolean;
  highlight: string | null;
}

type Patch = Partial<Record<"chip" | "search" | "account" | "month" | "category" | "children" | "merchant" | "from" | "to" | "spending" | "tx" | "view" | "focus", string | null>>;

/** Filters, search, month, account and the open transaction live in the URL (DESIGN.md section 6).
 *  Opening a transaction pushes a history entry so Back closes the sheet; filters replace. */
export function useActivityParams() {
  const sp = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();

  const chipRaw = sp.get("chip");
  const params: ActivityParams = {
    chip: CHIPS.includes(chipRaw as ActivityChip) ? (chipRaw as ActivityChip) : "all",
    search: sp.get("search") ?? "",
    accountId: sp.get("account"),
    month: sp.get("month"),
    categoryId: sp.get("category"),
    includeChildren: sp.get("children") === "1",
    merchant: sp.get("merchant"),
    fromMonth: sp.get("from"),
    toMonth: sp.get("to"),
    spendingOnly: sp.get("spending") === "1",
    tx: sp.get("tx"),
    view: sp.get("view") === "split" ? "split" : "detail",
    focusCategory: sp.get("focus") === "category",
    highlight: sp.get("highlight"),
  };

  const set = useCallback(
    (patch: Patch, mode: "replace" | "push" = "replace") => {
      const next = new URLSearchParams(window.location.search);
      for (const [k, v] of Object.entries(patch)) {
        if (v === null || v === undefined || v === "" || (k === "chip" && v === "all")) next.delete(k);
        else next.set(k, v);
      }
      const qs = next.toString();
      const url = qs ? `${pathname}?${qs}` : pathname;
      if (mode === "push") router.push(url, { scroll: false });
      else router.replace(url, { scroll: false });
    },
    [pathname, router],
  );

  return { params, set };
}
