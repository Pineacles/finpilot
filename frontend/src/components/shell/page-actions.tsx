"use client";

import { createContext, useContext, useEffect, useState } from "react";
import { createPortal } from "react-dom";

// One compact header row per page: the page puts its actions (and an optional short note such as
// the date) into the header next to the title instead of into extra rows above its first card.

interface Slots {
  actions: HTMLElement | null;
  meta: HTMLElement | null;
  setActions: (el: HTMLElement | null) => void;
  setMeta: (el: HTMLElement | null) => void;
  /** The page has its own primary action, so the header leaves out the general Add button. */
  ownPrimary: boolean;
  setOwnPrimary: (v: boolean) => void;
}

const HeaderSlots = createContext<Slots | null>(null);

export function HeaderSlotsProvider({ children }: { children: React.ReactNode }) {
  const [actions, setActions] = useState<HTMLElement | null>(null);
  const [meta, setMeta] = useState<HTMLElement | null>(null);
  const [ownPrimary, setOwnPrimary] = useState(false);
  return (
    <HeaderSlots.Provider value={{ actions, meta, setActions, setMeta, ownPrimary, setOwnPrimary }}>{children}</HeaderSlots.Provider>
  );
}

export function useHeaderSlots(): Slots {
  const s = useContext(HeaderSlots);
  if (!s) throw new Error("useHeaderSlots outside HeaderSlotsProvider");
  return s;
}

/** Actions shown in the page header, right of the title. Pass `primary` when they include the
 *  page's main action (for example Add trade), so the general Add button steps aside. */
export function PageActions({ children, primary = false }: { children: React.ReactNode; primary?: boolean }) {
  const { actions, setOwnPrimary } = useHeaderSlots();
  useEffect(() => {
    if (!primary) return;
    setOwnPrimary(true);
    return () => setOwnPrimary(false);
  }, [primary, setOwnPrimary]);
  return actions ? createPortal(children, actions) : null;
}

/** A short note beside the title (the date on the overview). */
export function PageMeta({ children }: { children: React.ReactNode }) {
  const { meta } = useHeaderSlots();
  return meta ? createPortal(children, meta) : null;
}
