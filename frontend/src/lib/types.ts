// Type definitions for the FinPilot API client.
// These are re-exported from api.ts for backward compatibility.
// For new code, import directly from '@/lib/types'.

// Types
export interface Overview {
  display_name: string;
  net_worth: number;
  portfolio_value: number;
  portfolio_pnl: number;
  portfolio_pnl_pct: number;
  accounts: { id: string; name: string; type: string; currency: string; balance: number | null; basis?: string | null }[];
  recent_transactions: { id: string; date: string; merchant: string; amount: number; currency: string; category_name: string | null }[];
  budget_health: { id: string; name: string; amount: number; period: string; spent: number }[];
}

export interface PortfolioSummary {
  total_value: number;
  total_cost: number;
  total_pnl: number;
  total_pnl_pct: number;
  cash_balance: number;
  net_deposits: number;
  /** Net deposits plus buys booked without a cash effect: the money put in. */
  invested: number;
  positions_count: number;
  positions: Position[];
  // Never silent: populated whenever a quote or FX lookup failed this
  // request (stale price shown, or a position excluded from CHF totals).
  warnings: string[];
}

export interface Position {
  id: string;
  symbol: string;
  name: string;
  quantity: number;
  avg_cost_price: number;
  currency: string;
  last_price: number | null;
  last_price_at: string | null;
  change: number;
  change_pct: number;
  unrealized_pnl: number;
  /** Foreign holdings only: unrealized_pnl = price_effect + currency_effect. */
  price_effect?: number | null;
  currency_effect?: number | null;
  pnl_pct: number;
  market_value: number;
  weight_pct: number;
  first_bought: string | null;
  trade_count: number;
  sparkline: number[];
  // asset_type groups holdings into ETFs vs Stocks on the portfolio page.
  asset_type: AssetType;
  /** The broker's own type from the import (Saxo: etf, stock, bond, ...); null when unknown. */
  instrument_type?: string | null;
  // Quote fetch failed this request AND the last known price is >15min old.
  price_stale: boolean;
  // No CHF exchange rate is known for this position's currency: market_value
  // and unrealized_pnl are 0.0 placeholders, not real numbers.
  fx_unavailable: boolean;
  /** Base currency per unit of `currency` (null for a base-currency price), the day it is from, and
   *  whether it is the last known rate because today's could not be fetched. */
  fx_rate?: number | null;
  fx_rate_date?: string | null;
  fx_rate_last_known?: boolean;
  // asset_type is "private" (no public listing, e.g. pre-IPO shares): the
  // price is never live-refreshed, so last_price is a manually-entered value.
  manual_price: boolean;
}

export interface WatchlistItem {
  id: string;
  symbol: string;
  added_at: string | null;
  price: number | null;
  change: number | null;
  change_pct: number | null;
  currency: string | null;
  name: string | null;
  quote_unavailable: boolean;
}

export interface Trade { id: string; symbol: string; type: string; quantity: number; price: number; fees: number; currency: string; date: string; total: number; total_chf: number; fees_chf: number }
export interface ValueTimelinePoint { date: string; value: number; cost: number; pnl: number; trades: { symbol: string; type: string; quantity: number; price: number }[] | null }
export interface PortfolioSnapshot { date: string; value: number; pnl: number }
export interface StockTransaction { id: string; symbol: string; type: string; quantity: number; price: number; fees: number; currency: string; executed_at: string }

export interface TransactionItem {
  id: string; account_id: string; date: string; merchant: string; amount: number; currency: string;
  original_amount: number | null; original_currency: string | null; category_id: string | null;
  category_name: string | null; parent_category_name: string | null; notes: string | null;
  external_ref: string | null; created_at: string;
  /** What the bank sent, shown muted under the merchant in lists. */
  description?: string; merchant_raw?: string | null; counterparty_name?: string | null;
}
export interface CreateTransaction { account_id: string; date: string; merchant: string; amount: number; currency?: string; category_id?: string; notes?: string }

export interface Category { id: string; name: string; type: string; icon: string | null; color: string | null; parent_id: string | null }

export interface Budget { id: string; name: string; category_id: string | null; category_name: string | null; amount: number; period: string; start_date: string; end_date: string | null; spent: number; remaining: number; pct_used: number; payment_count?: number; payment_days?: number }
export interface CreateBudget { name: string; category_id?: string; amount: number; period?: string; start_date: string; end_date?: string }

export interface SavingsGoal { id: string; name: string; target_amount: number; current_amount: number; target_date: string | null; currency: string; progress_pct: number; created_at: string }
export interface CreateGoal { name: string; target_amount: number; current_amount?: number; target_date?: string; currency?: string }

export interface Milestone { id: string; name: string; description: string | null; target_date: string | null; target_net_worth: number | null; target_savings: number | null; achieved: boolean; achieved_at: string | null }
export interface CreateMilestone { name: string; description?: string; target_date?: string; target_net_worth?: number; target_savings?: number }

export type RecurringFrequency = "weekly" | "monthly" | "yearly" | "quarterly";

export interface RecurringExpense {
  id: string; name: string; amount: number; currency: string; frequency: RecurringFrequency | string;
  next_due_date: string; category_id: string | null; category_name: string | null; active: boolean;
}
export interface CreateRecurringExpense {
  name: string; amount: number; currency?: string; frequency?: RecurringFrequency | string;
  next_due_date: string; category_id?: string;
}
export interface UpdateRecurringExpense {
  name?: string; amount?: number; currency?: string; frequency?: RecurringFrequency | string;
  next_due_date?: string; category_id?: string; active?: boolean;
}
// Auto-detected from transaction history, not yet a tracked RecurringExpense.
export interface RecurringSuggestion {
  merchant: string; amount: number; currency: string; frequency: RecurringFrequency | string;
  next_due_date: string; last_date: string; occurrences: number;
}

export interface MerchantRule { id: string; name: string; patterns: string; default_category_id: string | null; category_name: string | null; is_system: boolean; created_at: string | null }

export interface ImportLogEntry { msg: string; detail: string }
export interface SettlementResult { card_account_id: string; card_account_name: string; settled_amount: number; settlement_date: string; skipped: boolean }
export interface ImportResult { imported: number; skipped: number; categorized: number; uncategorized: number; total_rows: number; log?: ImportLogEntry[]; settlements?: SettlementResult[]; format?: string; saved_profile?: string }

// Credit-card settlement patterns (Feature A settings UI)
export interface CreditCardAccount { id: string; name: string; currency: string; settlement_patterns: string[] | null }

// Generic CSV column-mapper (Feature B)
export interface ColumnMapping {
  date_col: string;
  amount_col?: string | null;
  description_col?: string | null;
  debit_col?: string | null;
  credit_col?: string | null;
  date_format: string;
  decimal_separator: string;
  invert_amount: boolean;
  currency: string;
}
export interface CsvPreview { columns: string[]; rows: Record<string, string>[]; delimiter: string; encoding: string }
export interface ImportProfile { id: string; name: string; account_id: string | null; mapping: ColumnMapping; created_at: string }

export interface MonthlyStats {
  period: { year: number; month: number; start: string; end: string };
  summary: { income: number; expenses: number; net: number; savings_rate: number; avg_daily_spend: number; txn_count: number };
  comparison: Record<string, { current: number; previous: number; change: number; change_pct: number }>;
  categories: { id: string | null; name: string; color: string | null; total: number; count: number }[];
  top_merchants: { merchant: string; total: number; count: number }[];
  daily_spend: { date: string; amount: number }[];
  spending_velocity: { date: string; cumulative: number }[];
  budget_vs_actual: { name: string; category: string; budget: number; spent: number; remaining: number; pct: number }[];
  recurring_vs_discretionary: { recurring: number; discretionary: number };
  account_breakdown: { name: string; type: string; total: number; count: number }[];
}

export interface YearlyStats {
  period: { year: number };
  summary: { income: number; expenses: number; net: number; savings_rate: number; avg_monthly_spend: number; avg_monthly_income: number; txn_count: number };
  comparison: Record<string, { current: number; previous: number; change: number; change_pct: number }>;
  monthly: { month: number; income: number; expenses: number; net: number }[];
  categories: { id: string | null; name: string; color: string | null; total: number; count: number }[];
  category_trends: { month: number; category: string; total: number }[];
  top_merchants: { merchant: string; total: number; count: number }[];
  net_worth_history: { date: string; value: number; pnl: number }[];
}

export interface PublicPortfolio {
  display_name: string;
  total_value: number;
  total_cost: number;
  total_pnl: number;
  total_pnl_pct: number;
  cash_balance: number;
  base_currency: string;
  positions_count: number;
  positions: Position[];
  warnings: string[];
}

export interface SyncStatus { source: string; status: string; records_synced: number; synced_at: string | null; error_message: string | null }

export type AssetType = "equity" | "etf" | "index" | "crypto" | "bond" | "commodity" | "cash";
export type ClassificationSource = "auto" | "user" | "agent";

export interface SymbolClassification {
  symbol: string;
  asset_type: AssetType;
  source: ClassificationSource;
  updated_at: string;
}

// AI categorization test connection (Settings > AI section)
export interface AiTestResult {
  ok: boolean;
  provider: string;
  model: string;
  latency_ms: number;
  error: string | null;
  results: { merchant: string; category: string; confidence: number }[];
}


// Auth and agent keys (backend/app/schemas/auth.py)
export interface Me {
  id: string;
  email: string;
  display_name: string;
  base_currency: string;
  timezone: string;
  totp_enabled: boolean;
}

export interface TotpSetup {
  secret: string;
  otpauth_uri: string;
}

export type AgentScope = "read" | "write" | "ingest";

export interface AgentKey {
  id: string;
  name: string;
  prefix: string;
  scope: AgentScope;
  ingest_source: string | null;
  expires_at: string | null;
  last_used_at: string | null;
  revoked_at: string | null;
  created_at: string;
}

export interface AgentKeyCreated extends AgentKey {
  key: string;
}

// ---- Activity, review and the month tile (P6-03) ---------------------------------------------

export type TransactionStatus = "pending" | "booked" | "void";
export type TransactionKind = "regular" | "transfer" | "settlement" | "adjustment";

/** A row of GET /api/dashboard/transactions with the state fields the Activity list needs. */
export interface ActivityItem extends TransactionItem {
  /** Who set the category and how sure the classifier was (what Undo of a bulk change puts back). */
  category_source?: string | null;
  category_confidence?: number | null;
  amount_estimated: boolean;
  status: TransactionStatus;
  kind: TransactionKind;
  needs_review: boolean;
  /** A bookkeeping row the system derived (card bill stand-in, "card spending not itemised"), not a bank or card line. */
  derived?: boolean;
}

/** Category with its data hue slot (0 to 5), as the API returns it. */
export interface ToneCategory extends Category {
  color_index: number | null;
}

export interface ProvenanceNotification { id: string; source: string; received_at: string; status: string }
export interface ProvenanceBatch {
  id: string; file_name: string; connector: string; period_start: string | null; period_end: string | null; reconciliation: string;
}
export interface ProvenanceMergeEvent {
  at: string | null; event: string; batch_id: string | null;
  replaced: Record<string, { was: unknown; now: unknown }>; why: Record<string, unknown>;
}
export interface TransactionProvenance {
  source: string;
  source_refs: Record<string, string>;
  external_ref: string | null;
  category_source: string | null;
  notes_source: string | null;
  amount_estimated: boolean;
  import_batch: ProvenanceBatch | null;
  notifications: ProvenanceNotification[];
  merge_history: ProvenanceMergeEvent[];
  card_statement_id: string | null;
  transfer_peer_id: string | null;
  review_reason: string | null;
  fx_rate?: number | null;
}
export interface BankText {
  description: string; merchant_raw: string | null; counterparty_name: string | null; counterparty_iban: string | null;
  booking_date: string | null; value_date: string | null; imported_at: string | null;
}
export interface TransactionDetail extends ActivityItem { provenance: TransactionProvenance; bank?: BankText | null }

export interface MonthDueItem { id: string; name: string; amount: number; currency: string; frequency: string; due_date: string }
export interface MonthSummary {
  month: string;
  as_of: string;
  currency: string;
  spent: { total: number; pending: number; booked: number };
  cards: { account_id: string; name: string; currency: string; owed: number; owed_pending: number; owed_confirmed: number; owed_estimated: number }[];
  monthly_plan: number | null;
  payday: number | null;
  /** The payday on or before today: the pay period's first day; null without a payday. */
  period_start: string | null;
  /** Spent from period_start to today: the figure safe_to_spend is built on. */
  spent_period: { total: number; pending: number; booked: number } | null;
  next_payday: string | null;
  days_to_payday: number | null;
  still_due: { total: number; items: MonthDueItem[] } | null;
  safe_to_spend: number | null;
  needs_setup: string[];
}

export interface NetWorthSeriesPoint { date: string; net_worth: number; portfolio: number; bank: number; cash: number; card: number; held?: number }
export interface NetWorthSeries { currency: string; first_snapshot: string | null; resolution?: "daily" | "weekly"; points: NetWorthSeriesPoint[] }

export interface ReviewItem {
  kind: string;
  id: string;
  reason: string;
  account_id: string | null;
  occurred_at: string | null;
  difference: number | null;
  detail: Record<string, unknown>;
  actions: string[];
}
export interface ReviewQueue { items: ReviewItem[]; counts: Record<string, number> }

// ---- Split transactions (appended) ----------------------------------------------------------
/** One allocation of a split transaction: a positive part of its amount. */
export interface TransactionSplitPart { id: string; category_id: string; category_name: string | null; amount: number; note: string | null }
export interface ActivityItem { /** Allocations of a split transaction; 0 or absent = not split. */ split_count?: number }
export interface TransactionDetail { splits?: TransactionSplitPart[] }
