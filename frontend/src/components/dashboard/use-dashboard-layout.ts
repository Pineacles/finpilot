"use client";

import { useCallback, useMemo } from "react";
import { useSettingsQuery, useUpdateSettings } from "@/hooks/queries";
import { moveEntry, parseLayout, type WidgetSpan } from "@/lib/dashboard";
import { DEFAULT_LAYOUT, WIDGET_BY_ID, type LayoutItem, type WidgetId } from "./widget-registry";

const SETTINGS_KEY = "dashboard_layout";

/** Persists widget visibility, order and width as JSON under the `dashboard_layout` user setting
 *  (generic k/v store). Array order IS the display order. Every entry comes back with a span
 *  (saved, or the widget's default). */
export function useDashboardLayout() {
  const settingsQuery = useSettingsQuery();
  const updateSettings = useUpdateSettings();

  const layout: LayoutItem[] = useMemo(
    () =>
      (parseLayout(settingsQuery.data?.settings?.[SETTINGS_KEY], DEFAULT_LAYOUT) as LayoutItem[]).map((item) => ({
        ...item,
        span: item.span ?? WIDGET_BY_ID[item.id].defaultSpan,
      })),
    [settingsQuery.data],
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
    loading: settingsQuery.isLoading,
    saving: updateSettings.isPending,
    toggleVisible,
    moveUp: (id: WidgetId) => move(id, -1),
    moveDown: (id: WidgetId) => move(id, 1),
    setSpan,
    resetToDefault,
  };
}
