"use client";

import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";
import { useSettingsQuery, useUpdateSettings } from "@/hooks/queries";
import { pickLayoutRaw, readLayoutCache, writeLayoutCache } from "@/lib/layout-cache";
import { moveEntry, parseLayout, type WidgetSpan } from "@/lib/dashboard";
import { DEFAULT_LAYOUT, WIDGET_BY_ID, type LayoutItem, type WidgetId } from "./widget-registry";

const SETTINGS_KEY = "dashboard_layout";

const noopSubscribe = () => () => {};

/** Persists widget visibility, order and width as JSON under the `dashboard_layout` user setting
 *  (generic k/v store). Array order IS the display order. Every entry comes back with a span
 *  (saved, or the widget's default). */
export function useDashboardLayout() {
  const settingsQuery = useSettingsQuery();
  const updateSettings = useUpdateSettings();

  // The Overview never waits for the settings request: it paints the layout this browser saw last
  // time (or the default), then switches to the server's answer if that differs. Server render and
  // hydration use the default; the cached copy applies right after.
  const cached = useSyncExternalStore(noopSubscribe, readLayoutCache, () => null);
  const serverRaw = settingsQuery.data?.settings?.[SETTINGS_KEY];
  const raw = pickLayoutRaw(serverRaw, !!settingsQuery.data, cached);

  useEffect(() => {
    if (settingsQuery.data) writeLayoutCache(serverRaw);
  }, [settingsQuery.data, serverRaw]);

  const layout: LayoutItem[] = useMemo(
    () =>
      (parseLayout(raw, DEFAULT_LAYOUT) as LayoutItem[]).map((item) => ({
        ...item,
        span: item.span ?? WIDGET_BY_ID[item.id].defaultSpan,
      })),
    [raw],
  );

  const persist = useCallback(
    (next: LayoutItem[]) => updateSettings.mutateAsync({ [SETTINGS_KEY]: JSON.stringify(next) }),
    [updateSettings],
  );

  const toggleVisible = useCallback(
    (id: WidgetId) => persist(layout.map((item) => (item.id === id ? { ...item, visible: !item.visible } : item))),
    [layout, persist],
  );

  const move = useCallback(
    (id: WidgetId, direction: -1 | 1) => persist(moveEntry(layout, layout.findIndex((i) => i.id === id), direction)),
    [layout, persist],
  );

  const setSpan = useCallback(
    (id: WidgetId, span: WidgetSpan) => persist(layout.map((item) => (item.id === id ? { ...item, span } : item))),
    [layout, persist],
  );

  const resetToDefault = useCallback(() => persist(DEFAULT_LAYOUT), [persist]);

  return {
    layout,
    saving: updateSettings.isPending,
    toggleVisible,
    moveUp: (id: WidgetId) => move(id, -1),
    moveDown: (id: WidgetId) => move(id, 1),
    setSpan,
    resetToDefault,
  };
}
