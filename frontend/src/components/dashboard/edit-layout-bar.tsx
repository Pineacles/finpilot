"use client";

import { useState } from "react";
import { ArrowDown, ArrowUp, Eye, EyeOff, LayoutGrid, RotateCcw, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { SegmentedControl } from "@/components/fp/segmented-control";
import { SPANS, type WidgetSpan } from "@/lib/dashboard";
import { cn } from "@/lib/utils";
import { PageActions } from "@/components/shell/page-actions";
import { useDashboardLayout } from "./use-dashboard-layout";
import { WIDGET_BY_ID } from "./widget-registry";

const SPAN_LABEL: Record<WidgetSpan, string> = { 4: "Third", 6: "Half", 8: "Two thirds", 12: "Full" };

/** "Edit layout" toggle and the panel it opens: show or hide each widget, Move up, Move down and
 *  Size (a third, half, two thirds or full width on desktop). Saved through useDashboardLayout,
 *  so the grid re-renders from the shared settings query. */
export function EditLayoutBar() {
  const [editing, setEditing] = useState(false);
  const { layout, saving, toggleVisible, moveUp, moveDown, setSpan, resetToDefault } = useDashboardLayout();

  return (
    <>
      <PageActions>
        <Button variant="outline" onClick={() => setEditing((v) => !v)} aria-expanded={editing} aria-controls="layout-editor" aria-label={editing ? "Done editing the layout" : "Edit layout"}>
          {editing ? <X aria-hidden="true" /> : <LayoutGrid aria-hidden="true" />}
          <span className="max-md:sr-only">{editing ? "Done" : "Edit layout"}</span>
        </Button>
      </PageActions>

      {editing && (
        <Card id="layout-editor" className="mb-1">
          <CardContent className="flex flex-col gap-1">
            <div className="mb-2 flex items-center justify-between gap-3">
              <p className="type-meta text-muted-foreground">Show, hide, reorder and resize the widgets. Sizes apply on larger screens.</p>
              <Button variant="ghost" size="sm" onClick={() => void resetToDefault()} disabled={saving}>
                <RotateCcw aria-hidden="true" />
                Reset
              </Button>
            </div>
            <ul className="flex flex-col">
              {layout.map((item, i) => {
                const widget = WIDGET_BY_ID[item.id];
                return (
                  <li key={item.id} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 border-b border-border py-2 last:border-0">
                    <div className="flex min-w-0 items-center gap-1">
                      <Button
                        variant="ghost"
                        size="icon"
                        onClick={() => void toggleVisible(item.id)}
                        disabled={saving}
                        aria-label={`${item.visible ? "Hide" : "Show"} ${widget.label}`}
                        aria-pressed={item.visible}
                      >
                        {item.visible ? <Eye aria-hidden="true" /> : <EyeOff aria-hidden="true" />}
                      </Button>
                      <span className={cn("truncate text-[14px] font-[580]", !item.visible && "text-muted-foreground")}>{widget.label}</span>
                    </div>
                    <div className="flex items-center gap-1">
                      <SegmentedControl
                        aria-label={`Width of ${widget.label}`}
                        size="sm"
                        value={String(item.span) as `${WidgetSpan}`}
                        onValueChange={(v) => void setSpan(item.id, Number(v) as WidgetSpan)}
                        options={SPANS.map((s) => ({ value: String(s) as `${WidgetSpan}`, label: SPAN_LABEL[s] }))}
                        className="max-md:hidden"
                      />
                      <Button variant="ghost" size="icon" onClick={() => void moveUp(item.id)} disabled={saving || i === 0} aria-label={`Move ${widget.label} up`}>
                        <ArrowUp aria-hidden="true" />
                      </Button>
                      <Button variant="ghost" size="icon" onClick={() => void moveDown(item.id)} disabled={saving || i === layout.length - 1} aria-label={`Move ${widget.label} down`}>
                        <ArrowDown aria-hidden="true" />
                      </Button>
                    </div>
                  </li>
                );
              })}
            </ul>
          </CardContent>
        </Card>
      )}
    </>
  );
}
