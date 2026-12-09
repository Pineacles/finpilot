"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { rangeBetween } from "@/lib/activity";

// Which rows of the list are selected. The list is in select mode while at least one row is selected
// (the last one deselected ends it). Shift-click adds the range from the last row touched.

export interface Selection {
  selected: ReadonlySet<string>;
  selecting: boolean;
  toggle: (id: string, shift?: boolean) => void;
  /** Select this row and enter select mode (long press, the X key). */
  start: (id: string) => void;
  clear: () => void;
}

const Ctx = createContext<Selection | null>(null);

/** The selection of the list under it, or null where rows cannot be selected. */
export function useSelection(): Selection | null {
  return useContext(Ctx);
}

/** `order` is the ids in the order they are shown, for shift ranges. */
export function SelectionProvider({ order, children }: { order: readonly string[]; children: React.ReactNode }) {
  const [chosen, setSelected] = useState<ReadonlySet<string>>(new Set());
  // Rows that left the list (deleted, filtered out) leave the selection too.
  const selected = useMemo(() => {
    const here = new Set(order);
    const kept = [...chosen].filter((id) => here.has(id));
    return kept.length === chosen.size ? chosen : new Set(kept);
  }, [chosen, order]);
  const anchor = useRef<string | null>(null);
  const orderRef = useRef(order);
  useEffect(() => { orderRef.current = order; }, [order]);

  const toggle = useCallback((id: string, shift = false) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (shift && anchor.current && anchor.current !== id) {
        for (const x of rangeBetween(orderRef.current, anchor.current, id)) next.add(x);
      } else if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    anchor.current = id;
  }, []);
  const start = useCallback((id: string) => {
    setSelected((prev) => new Set(prev).add(id));
    anchor.current = id;
  }, []);
  const clear = useCallback(() => { setSelected(new Set()); anchor.current = null; }, []);

  useEffect(() => {
    if (selected.size === 0) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape" && !document.querySelector("[role=dialog], [role=alertdialog]")) clear(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [selected.size, clear]);

  const value = useMemo<Selection>(() => ({ selected, selecting: selected.size > 0, toggle, start, clear }), [selected, toggle, start, clear]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
