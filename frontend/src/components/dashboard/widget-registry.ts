import type { ComponentType } from "react";
import type { LayoutEntry, WidgetSpan } from "@/lib/dashboard";
import { NetWorthWidget } from "./net-worth-widget";
import { MonthTile } from "./month-tile";
import { AccountsWidget } from "./accounts-widget";
import { PortfolioSnapshotWidget } from "./portfolio-snapshot-widget";
import { RecentTransactionsWidget } from "./recent-transactions-widget";
import { BudgetHealthWidget } from "./budget-health-widget";
import { UpcomingPaymentsWidget } from "./upcoming-payments-widget";
import { SpendingWidget } from "./spending-widget";
import { WeeklyRecapWidget } from "./weekly-recap-widget";

export type WidgetId =
  | "net-worth"
  | "month-summary"
  | "spending"
  | "accounts"
  | "budget-health"
  | "upcoming-payments"
  | "weekly-recap"
  | "portfolio-snapshot"
  | "recent-transactions";

export interface WidgetDef {
  id: WidgetId;
  label: string;
  component: ComponentType;
  /** Columns of the 12-column desktop grid in the default layout. */
  defaultSpan: WidgetSpan;
}

/** Every widget the dashboard can show, in default order. The first screen answers three questions:
 *  what am I worth (net worth, month so far), what did this month cost and on what (spending), and
 *  what is coming up (upcoming payments). Adding a widget is an entry here plus a component in this
 *  directory. */
export const WIDGET_REGISTRY: WidgetDef[] = [
  { id: "net-worth", label: "Net worth", component: NetWorthWidget, defaultSpan: 8 },
  { id: "month-summary", label: "Month so far", component: MonthTile, defaultSpan: 4 },
  { id: "spending", label: "What this month cost", component: SpendingWidget, defaultSpan: 8 },
  { id: "upcoming-payments", label: "Upcoming payments", component: UpcomingPaymentsWidget, defaultSpan: 4 },
  { id: "weekly-recap", label: "Last week", component: WeeklyRecapWidget, defaultSpan: 12 },
  { id: "accounts", label: "Accounts", component: AccountsWidget, defaultSpan: 6 },
  { id: "budget-health", label: "Budgets", component: BudgetHealthWidget, defaultSpan: 6 },
  { id: "portfolio-snapshot", label: "Portfolio", component: PortfolioSnapshotWidget, defaultSpan: 6 },
  { id: "recent-transactions", label: "Recent activity", component: RecentTransactionsWidget, defaultSpan: 6 },
];

export const WIDGET_BY_ID: Record<WidgetId, WidgetDef> = Object.fromEntries(
  WIDGET_REGISTRY.map((w) => [w.id, w]),
) as Record<WidgetId, WidgetDef>;

export interface LayoutItem extends LayoutEntry {
  id: WidgetId;
}

/** Default layout: everything visible, default widths. */
export const DEFAULT_LAYOUT: LayoutItem[] = WIDGET_REGISTRY.map((w) => ({ id: w.id, visible: true, span: w.defaultSpan }));
