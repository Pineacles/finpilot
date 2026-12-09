"use client";

import { useRef, useState } from "react";
import { motion } from "motion/react";
import { Check, MoreHorizontal, Repeat, Split, Tag, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Money } from "@/components/fp/money";
import { StatusBadge } from "@/components/fp/status-badge";
import { InlineCategory } from "@/components/activity/inline-category";
import { useSelection } from "@/components/activity/selection";
import { initial, isTransfer, rowState } from "@/lib/activity";
import { rawLine } from "@/lib/bank";
import { amount as money, listDate } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { ToneSlot } from "@/lib/tone";
import type { ActivityItem } from "@/lib/types";

// One transaction row (DESIGN.md sections 7, 8 and 11). The row is a button; Enter opens the detail.
// Desktop: Category, Split and More appear on hover and focus. Phone: swipe left reveals the same
// two actions (touch and pen only, never a mouse). Both are also in the detail sheet.

const SWIPE_WIDTH = 160;

export interface TransactionRowProps {
  t: ActivityItem;
  /** Rows near the top of the list move, enter and leave with layout animations; the long tail
   *  stays plain (the list passes false past its first rows and under reduced motion). */
  animated?: boolean;
  accountName?: string;
  tone: ToneSlot | null;
  onOpen: (id: string) => void;
  onCategory: (id: string) => void;
  onSplit: (id: string) => void;
  onDelete: (id: string) => void;
}

const ROW_CLASS = "group/row relative overflow-hidden first:rounded-t-[inherit] last:rounded-b-[inherit]";

/** The row's <li>. Animated: it slides when rows above it come or go, fades up when it appears and
 *  collapses when it is deleted (the parent list wraps rows in AnimatePresence). Plain: CSS row-in. */
function RowShell({ animated, children }: { animated?: boolean; children: React.ReactNode }) {
  if (!animated) return <li className={cn("row-in", ROW_CLASS)}>{children}</li>;
  return (
    <motion.li
      layout="position"
      className={ROW_CLASS}
      initial={{ opacity: 0, y: 4 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, height: 0 }}
      transition={{ duration: 0.2, ease: [0.22, 1, 0.36, 1] }}
    >
      {children}
    </motion.li>
  );
}

export function TransactionRow({ t, animated, accountName, tone, onOpen, onCategory, onSplit, onDelete }: TransactionRowProps) {
  const state = rowState(t);
  const [offset, setOffset] = useState(0);
  const [dragging, setDragging] = useState(false);
  const drag = useRef<{ x: number; y: number; start: number; axis: "x" | "y" | null } | null>(null);
  const suppressClick = useRef(false);
  const sel = useSelection();
  const selecting = !!sel?.selecting;
  const isSelected = !!sel?.selected.has(t.id);
  const pressTimer = useRef<number | null>(null);
  const pressFired = useRef(false);
  const cancelPress = () => {
    if (pressTimer.current != null) window.clearTimeout(pressTimer.current);
    pressTimer.current = null;
  };

  const onPointerDown = (e: React.PointerEvent) => {
    if (e.pointerType === "mouse" || selecting) return;
    drag.current = { x: e.clientX, y: e.clientY, start: offset, axis: null };
    // A long press on a touch screen starts selecting this row.
    if (sel) {
      pressTimer.current = window.setTimeout(() => {
        pressTimer.current = null;
        if (drag.current && !drag.current.axis) {
          pressFired.current = true;
          suppressClick.current = true;
          drag.current = null;
          navigator.vibrate?.(8);
          sel.start(t.id);
        }
      }, 450);
    }
  };
  const onPointerMove = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (Math.abs(dx) > 8 || Math.abs(dy) > 8) cancelPress();
    if (!d.axis && (Math.abs(dx) > 8 || Math.abs(dy) > 8)) d.axis = Math.abs(dx) > Math.abs(dy) ? "x" : "y";
    if (d.axis !== "x") return;
    setDragging(true);
    suppressClick.current = true;
    setOffset(Math.max(-SWIPE_WIDTH, Math.min(0, d.start + dx)));
  };
  const endDrag = () => {
    cancelPress();
    if (pressFired.current) {
      pressFired.current = false;
      setTimeout(() => { suppressClick.current = false; }, 0);
    }
    const d = drag.current;
    drag.current = null;
    if (d?.axis === "x") {
      setDragging(false);
      // Releasing past 40% of the action width commits.
      setOffset((o) => (o < -SWIPE_WIDTH * 0.4 ? -SWIPE_WIDTH : 0));
      setTimeout(() => { suppressClick.current = false; }, 0);
    }
  };
  const open = offset < 0;
  const close = () => setOffset(0);

  const raw = rawLine(t);
  const meta: string[] = [];
  if (accountName) meta.push(accountName);
  if (state === "pending") meta.push(listDate(t.date));

  return (
    <RowShell animated={animated}>
      {/* swipe actions, behind the row; hidden until the row moves */}
      <div
        className={cn("absolute inset-y-0 right-0 flex md:hidden", !open && !dragging && "invisible")}
        style={{ width: SWIPE_WIDTH }}
        aria-hidden={!open}
      >
        <button
          type="button"
          tabIndex={open ? 0 : -1}
          onClick={() => { close(); onCategory(t.id); }}
          className="flex flex-1 flex-col items-center justify-center gap-1 bg-primary text-[12px] font-semibold text-primary-foreground"
        >
          <Tag className="size-4" aria-hidden="true" />
          Category
        </button>
        <button
          type="button"
          tabIndex={open ? 0 : -1}
          onClick={() => { close(); onSplit(t.id); }}
          className="flex flex-1 flex-col items-center justify-center gap-1 bg-foreground text-[12px] font-semibold text-background"
        >
          <Split className="size-4" aria-hidden="true" />
          Split
        </button>
      </div>

      <div
        className={cn("relative", !dragging && "transition-transform duration-200 ease-out motion-reduce:transition-none")}
        style={{ transform: offset ? `translateX(${offset}px)` : undefined, touchAction: "pan-y" }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
      >
        {/* The row's own click target lies under the content; the category chip and the checkbox sit
            above it, so no button is nested in another. */}
        <button
          type="button"
          data-tx={t.id}
          aria-label={`${t.merchant}, ${isTransfer(t) ? "transfer" : (t.split_count ? `split in ${t.split_count}` : (t.category_name ?? "no category"))}, ${money(t.amount)}${state === "pending" ? ", pending" : ""}`}
          aria-pressed={selecting ? isSelected : undefined}
          onClick={(e) => {
            if (suppressClick.current) return;
            if (sel && (selecting || e.shiftKey)) { sel.toggle(t.id, e.shiftKey); return; }
            if (open) { close(); return; }
            onOpen(t.id);
          }}
          className={cn(
            "press absolute inset-0 rounded-[inherit] outline-none hover:bg-muted/60 focus-visible:bg-muted/60 focus-visible:outline-2 focus-visible:outline-solid focus-visible:-outline-offset-2 focus-visible:outline-ring",
            isSelected && "bg-primary/10 hover:bg-primary/15",
          )}
        />
        <div className="pointer-events-none relative flex min-h-[60px] items-center gap-3 px-1.5 py-2.5 md:px-2">
          <span className="relative size-9 shrink-0">
            <span
              className={cn(
                "tone-chip size-9 text-[13px] font-semibold text-foreground",
                state === "pending" && "border-[1.5px] border-dashed border-pending/60 bg-transparent shadow-none",
                sel && (selecting ? "invisible" : "md:group-focus-within/row:invisible md:group-hover/row:invisible"),
              )}
              aria-hidden="true"
            >
              {state === "transfer" ? <Repeat className="size-4 text-muted-foreground" /> : initial(t.merchant)}
            </span>
            {sel && (
              <button
                type="button"
                role="checkbox"
                aria-checked={isSelected}
                aria-label={`Select ${t.merchant}`}
                onClick={(e) => sel.toggle(t.id, e.shiftKey)}
                className={cn(
                  "pointer-events-auto absolute inset-0 z-10 items-center justify-center rounded-[10px] border outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring",
                  selecting ? "flex" : "hidden md:flex md:opacity-0 md:focus-visible:opacity-100 md:group-focus-within/row:opacity-100 md:group-hover/row:opacity-100",
                  isSelected ? "border-transparent bg-primary text-primary-foreground" : "border-border bg-card text-transparent",
                )}
              >
                <Check className="size-4" aria-hidden="true" />
              </button>
            )}
          </span>
          <span className="flex min-w-0 flex-1 flex-col gap-0.5">
            <span className="truncate text-[14px] font-[580] leading-snug text-foreground" translate="no">{t.merchant}</span>
            {raw && <span className="mono truncate text-[11.5px] leading-snug text-muted-foreground/80" title={raw}>{raw}</span>}
            <span className="flex min-w-0 items-center gap-1.5 type-meta text-muted-foreground">
              {isTransfer(t) ? (
                <span className="truncate">Transfer, not spending{accountName ? `, ${accountName}` : ""}</span>
              ) : t.split_count ? (
                <span className="truncate">Split in {t.split_count}{meta.length ? `, ${meta.join(", ")}` : ""}</span>
              ) : (
                <>
                  <InlineCategory t={t} tone={tone} label={t.category_name ?? "No category"} />
                  {meta.length ? <span className="truncate">{meta.join(", ")}</span> : null}
                </>
              )}
            </span>
          </span>
          <span className="flex shrink-0 flex-col items-end gap-1.5 pl-1">
            <span className="flex items-baseline gap-1">
              {t.amount_estimated && <span className="type-meta text-muted-foreground" title="Estimate until the statement arrives">≈</span>}
              <Money value={t.amount} size="row" state={state} />
            </span>
            {state === "pending" && <StatusBadge status="pending" className="h-[22px]" />}
            {state === "transfer" && <StatusBadge status="transfer" className="h-[22px]" />}
          </span>
        </div>

        {/* desktop actions, visible on hover and focus */}
        <div className={cn("absolute top-1/2 right-[120px] z-10 -translate-y-1/2 items-center gap-1 opacity-0 transition-opacity duration-120 group-focus-within/row:opacity-100 group-hover/row:opacity-100", selecting ? "hidden" : "hidden md:flex")}>
          {state !== "transfer" && (
            <Button variant="outline" size="sm" onClick={() => onCategory(t.id)}>
              <Tag aria-hidden="true" />
              Category
            </Button>
          )}
          {state !== "transfer" && (
            <Button variant="outline" size="sm" onClick={() => onSplit(t.id)}>
              <Split aria-hidden="true" />
              Split
            </Button>
          )}
          <DropdownMenu>
            <DropdownMenuTrigger render={<Button variant="outline" size="icon-sm" aria-label={`More actions for ${t.merchant}`} />}>
              <MoreHorizontal aria-hidden="true" />
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onClick={() => onOpen(t.id)}>Open details</DropdownMenuItem>
              <DropdownMenuItem onClick={() => onDelete(t.id)}>
                <Trash2 aria-hidden="true" />
                Delete
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </div>
    </RowShell>
  );
}
