// Keyboard shortcuts of the Activity list: J and K move between rows, C changes the focused row's
// category, X selects it, / jumps to the search field. Pure, so node --test can run activity-keys.test.mjs.

export type ActivityShortcut = "next" | "prev" | "category" | "search" | "select";

export interface KeyInput {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  /** The key went to a text field, select or editable element. */
  typing: boolean;
  /** A sheet or dialog is open over the list. */
  overlayOpen: boolean;
}

export function activityShortcut(e: KeyInput): ActivityShortcut | null {
  if (e.ctrlKey || e.metaKey || e.altKey || e.typing || e.overlayOpen) return null;
  switch (e.key.toLowerCase()) {
    case "j": return "next";
    case "k": return "prev";
    case "c": return "category";
    case "x": return "select";
    case "/": return "search";
    default: return null;
  }
}

/** The index of the row to focus after a move, or -1 when there are no rows. Starts at the top
 *  (bottom for "prev") when nothing is focused, and stops at the ends. */
export function moveFocus(current: number, count: number, dir: "next" | "prev"): number {
  if (count <= 0) return -1;
  if (current < 0) return dir === "next" ? 0 : count - 1;
  return Math.min(count - 1, Math.max(0, current + (dir === "next" ? 1 : -1)));
}

/** The index of the first row that is on screen: the first whose bottom edge is below `top` (the
 *  bottom of the sticky header) and whose top edge is above `viewport`. -1 when none is. J and K start
 *  here when no row is focused, so after scrolling deep they do not jump back to the top of the list. */
export function firstVisible(rects: ReadonlyArray<{ top: number; bottom: number }>, top: number, viewport: number): number {
  return rects.findIndex((r) => r.bottom > top && r.top < viewport);
}
