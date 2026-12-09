// Response shapes of the refined-glass screens: accounts and card, portfolio, budgets and goals,
// statistics. They mirror backend/app/schemas (month.py, reconcile_status.py, holding.py, stats.py,
// dashboard.py). Money arrives as JSON numbers.

import type { Category, PortfolioSummary, Position } from "@/lib/types";

// ---- Accounts and card -------------------------------------------------------------------------

export interface AccountRow {
  id: string;
  name: string;
  type: string; // bank | credit_card | brokerage | ...
  currency: string;
  balance: number;
  balance_date: string | null;
  booked_balance: number | null;
  available_balance: number | null;
  owed: number | null;
  owed_pending: number | null;
  owed_confirmed: number | null;
  owed_estimated: number | null;
  settlement_account_id: string | null;
  reconciled_through: string | null;
  settlement_patterns: string[] | null;
  /** Pension-like account: value, paid in, and the result once a real value was entered. */
  held?: HeldFigures | null;
}

export interface HeldFigures {
  basis: "paid_in" | "entered";
  value: number;
  paid_in: number;
  gain: number | null;
  return_pct: number | null;
}

export interface CardBill {
  account_id: string;
  name: string;
  currency: string;
  owed: number;
  owed_pending: number;
  owed_confirmed: number;
  owed_estimated: number;
}

export interface MonthSummary {
  month: string; // YYYY-MM
  as_of: string;
  currency: string;
  spent: { total: number; pending: number; booked: number };
  cards: CardBill[];
  monthly_plan: number | null;
  payday: number | null;
  next_payday: string | null;
  days_to_payday: number | null;
  still_due: { total: number; items: { id: string; name: string; amount: number; currency: string; frequency: string; due_date: string }[] } | null;
  safe_to_spend: number | null;
  needs_setup: string[];
}

export type ReconcileStatus = "balanced" | "unverified" | "gap" | "mismatch";

export interface StatementCheck {
  id: string;
  source: "statement" | "card_bill";
  status: ReconcileStatus;
  period_start: string | null;
  period_end: string | null;
  statement_total: number | null;
  difference: number | null;
  accepted: boolean;
  reason: string | null;
  label: string | null;
}

export interface AccountReconcile {
  account_id: string;
  name: string;
  kind: "bank" | "card";
  currency: string;
  status: ReconcileStatus;
  reconciled_through: string | null;
  statement_count: number;
  statements: StatementCheck[];
}

// ---- Portfolio ---------------------------------------------------------------------------------

export type HoldingRange = "1D" | "1W" | "1M" | "1Y" | "ALL";

export interface PricePoint {
  date: string; // YYYY-MM-DD, or YYYY-MM-DD HH:MM (UTC) for 1D and 1W
  close: number;
}

export interface TradeMarker {
  id: string;
  type: "buy" | "sell" | "dividend" | string;
  date: string;
  executed_at: string;
  units: number;
  price: number;
  fees: number;
  amount: number;
  currency: string;
}

export interface HoldingDetail {
  symbol: string;
  name: string;
  currency: string;
  base_currency: string;
  asset_type: string;
  color_index: number | null;
  position_id: string | null;
  closed: boolean;
  units: number;
  last_price: number | null;
  last_price_at: string | null;
  price_stale: boolean;
  fx_unavailable: boolean;
  fx_rate?: number | null;
  fx_rate_date?: string | null;
  fx_rate_last_known?: boolean;
  value: number;
  avg_cost: number | null;
  cost_basis: number;
  pnl: number;
  /** Foreign holdings only: pnl = price_effect + currency_effect (null for the base currency). */
  price_effect: number | null;
  currency_effect: number | null;
  pnl_pct: number;
  today_change: number;
  today_change_pct: number;
  weight_pct: number;
  dividends_total: number;
  first_bought: string | null;
  series: {
    range: HoldingRange;
    interval: string;
    source: "market" | "trades" | "none" | string;
    sparse: boolean;
    note: string | null;
    points: PricePoint[];
  };
  trades: TradeMarker[]; // oldest first
  warnings: string[];
}

export interface TradeUpdate {
  symbol?: string;
  type?: "buy" | "sell" | "deposit" | "withdraw" | "dividend" | "fee" | "interest";
  quantity?: number;
  price?: number;
  fees?: number;
  date?: string;
}

export type ColoredPosition = Position & { color_index: number | null };
export type PortfolioView = Omit<PortfolioSummary, "positions"> & { base_currency: string; positions: ColoredPosition[] };

// ---- Budgets and goals -------------------------------------------------------------------------

export type ColoredCategory = Category & { color_index: number | null };

// ---- Statistics --------------------------------------------------------------------------------

export interface SpendingCategory {
  category_id: string | null;
  name: string;
  color_index: number | null;
  total: number;
  pending: number;
}

export interface SpendingMonth {
  month: string; // YYYY-MM
  running: boolean;
  total: number;
  pending: number;
  categories: SpendingCategory[];
}

export interface SpendingLegendEntry {
  category_id: string | null;
  name: string;
  color_index: number | null;
  total: number;
}

export interface SpendingByMonth {
  currency: string;
  level: "category" | "parent";
  months: SpendingMonth[];
  legend: SpendingLegendEntry[];
}

export interface NetWorthPoint {
  date: string;
  net_worth: number;
  portfolio: number;
  bank: number;
  cash: number;
  card: number;
}

export interface NetWorthSeries {
  currency: string;
  first_snapshot: string | null;
  resolution?: "daily" | "weekly";
  points: NetWorthPoint[];
}

// ---- Transactions as the list route returns them (status, kind and estimate flags) ------------

import type { TransactionItem } from "@/lib/types";
export type TxRow = TransactionItem & { status?: string; kind?: string; amount_estimated?: boolean };

// ---- Loan scenarios ("Can I afford it?") -------------------------------------------------------

export interface LoanInputs {
  price: number;
  down_payment: number;
  interest_pct: number;
  term_months: number;
  insurance_monthly: number;
  fuel_monthly: number;
  tax_yearly: number;
  maintenance_monthly: number;
  current_car_monthly: number | null;
  net_salary_monthly: number | null;
  spending_monthly: number | null;
}

export interface LoanResult {
  financed: number;
  instalment: number;
  total_interest: number;
  running_monthly: number;
  total_monthly: number;
  free_before: number;
  free_after: number;
  savings_rate_before: number | null;
  savings_rate_after: number | null;
  needed_capacity: number;
  capacity_gap: number;
  credit_check_passes: boolean;
  cash_after_down_payment: number;
  net_salary: number;
  spending: number;
  cash: number;
}

export interface LoanScenario extends LoanInputs {
  id: string;
  name: string;
  created_at: string;
  result: LoanResult;
}

export interface LoanBaseline {
  net_salary: number;
  spending: number;
  cash: number;
  months: number;
}

export interface Reserve {
  cash: number;
  spending: number;
  months: number | null;
  target_months: number;
  target_amount: number;
  state: "low" | "building" | "reached" | "unknown";
}

export interface CardGapMonth {
  month: string; // YYYY-MM
  amount: number;
}

// ---- Averages per category and the category page ----------------------------------------------

export interface AverageFigures {
  monthly_average: number;
  median_month: number;
  min_month: number;
  max_month: number;
  last_month: number;
  current_month: number;
  period_total: number;
  payments: number;
  /** One entry per full month, oldest first; null before the first recorded payment. */
  series: Array<number | null>;
}

export interface CategoryBudgetFigure {
  amount: number;
  period: string;
  monthly: number;
  own_average: number;
  state: "under" | "over" | "on";
}

export interface CategoryAverage {
  category_id: string | null;
  name: string;
  type: string | null;
  parent_id: string | null;
  color: string | null;
  color_index: number | null;
  icon: string | null;
  own: AverageFigures;
  total: AverageFigures;
  share: number;
  budget: CategoryBudgetFigure | null;
  suggested_budget: number | null;
  /** The same rule on the category's own lines (a budget counts those only). */
  own_suggested_budget: number | null;
  children: CategoryAverage[];
}

export interface CategoryAverages {
  currency: string;
  kind: "expense" | "income";
  months: number;
  months_counted: number;
  window_start: string;
  window_end: string;
  current_month: string;
  month_labels: string[];
  total: AverageFigures;
  categories: CategoryAverage[];
}

export interface MerchantSpending {
  merchant: string;
  total: number;
  payments: number;
  average: number;
  /** Percent of all spending in the window. */
  share: number;
  /** One amount per month of the window, oldest first. */
  series: number[];
}

export interface MerchantSpendingResponse {
  currency: string;
  months: number;
  month_labels: string[];
  total: number;
  merchant_count: number;
  merchants: MerchantSpending[];
}

export interface CategoryDetail {
  currency: string;
  kind: "expense" | "income";
  category: {
    id: string;
    name: string;
    type: string;
    icon: string | null;
    color: string | null;
    color_index: number | null;
    parent_id: string | null;
    parent_name: string | null;
  };
  months: number;
  this_month: number;
  last_month: number;
  monthly_average: number;
  median_month: number;
  period_total: number;
  payments: number;
  months_list: Array<{ month: string; total: number; running: boolean }>;
  top_merchants: Array<{ merchant: string; total: number; payments: number }>;
  children: Array<{ category_id: string; name: string; color_index: number | null; total_in_period: number; this_month: number; monthly_average: number }>;
  own_this_month: number;
  budgets: Array<{ id: string; name: string; amount: number; period: string; spent: number; remaining: number; pct_used: number }>;
  suggested_budget: number | null;
}
