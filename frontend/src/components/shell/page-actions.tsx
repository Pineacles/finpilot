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
  /** A page that is called after what it shows (a category) replaces the route's generic title. */
  title: PageTitleValue | null;
  setTitle: (t: PageTitleValue | null) => void;
}

export interface PageTitleValue { text: string; back?: { href: string; label: string } }

const HeaderSlots = createContext<Slots | null>(null);

export function HeaderSlotsProvider({ children }: { children: React.ReactNode }) {
  const [actions, setActions] = useState<HTMLElement | null>(null);
  const [meta, setMeta] = useState<HTMLElement | null>(null);
  const [ownPrimary, setOwnPrimary] = useState(false);
  const [title, setTitle] = useState<PageTitleValue | null>(null);
  return (
    <HeaderSlots.Provider value={{ actions, meta, setActions, setMeta, ownPrimary, setOwnPrimary, title, setTitle }}>{children}</HeaderSlots.Provider>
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

/** Makes `text` the page title (with an optional back link above it) while the page is shown. */
export function PageTitle({ text, back }: { text: string; back?: { href: string; label: string } }) {
  const { setTitle } = useHeaderSlots();
  const href = back?.href;
  const label = back?.label;
  useEffect(() => {
    setTitle({ text, back: href && label ? { href, label } : undefined });
    return () => setTitle(null);
  }, [text, href, label, setTitle]);
  return null;
}

/** The browser tab title: "<page>, FinPilot", with the page's own name when it has one (a category). */
export function DocumentTitle({ fallback }: { fallback: string | null }) {
  const { title } = useHeaderSlots();
  const name = title?.text ?? fallback;
  useEffect(() => {
    const text = name ? `${name}, FinPilot` : "FinPilot";
    const apply = () => {
      if (document.title !== text) document.title = text;
    };
    apply();
    // The framework writes its own title again after hydration and as a route settles, at a moment
    // no timer can know; watch the head and say ours again whenever it differs.
    const watch = new MutationObserver(apply);
    watch.observe(document.head, { childList: true, subtree: true, characterData: true });
    return () => watch.disconnect();
  }, [name]);
  return null;
}
