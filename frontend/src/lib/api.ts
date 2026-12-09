// All API calls go through the Next.js proxy at /api/* (same origin)
// The proxy forwards to the backend at localhost:8001

// Import all types for use within this file.
// They are also re-exported at the bottom so callers can import from '@/lib/api'.
import type { MerchantPreview } from "@/lib/rule-preview";
import type {
  Overview, PortfolioSummary, PortfolioSnapshot, ValueTimelinePoint, Trade,
  StockTransaction, PublicPortfolio, TransactionItem,
  CreateTransaction, Category, Budget, CreateBudget, SavingsGoal, CreateGoal,
  Milestone, CreateMilestone, MerchantRule, ImportResult, MonthlyStats,
  YearlyStats, SyncStatus,
  SymbolClassification, AssetType, WatchlistItem,
  CreditCardAccount, ColumnMapping, CsvPreview, ImportProfile,
  RecurringExpense, CreateRecurringExpense, RecurringSuggestion,
  AiTestResult, Me, TotpSetup, AgentKey, AgentKeyCreated, AgentScope,
} from "@/lib/types";

// Structured 422 detail from a currency mismatch on POST .../trade: see
// backend/app/services/portfolio_service.py CurrencyMismatchError.
export interface CurrencyMismatchDetail {
  error: "currency_mismatch";
  message: string;
  ticker: string;
  user_currency: string;
  quote_currency: string;
  suggested_ticker: string | null;
}

// Thrown by request() on any non-2xx response. `detail` preserves the raw
// (possibly structured) FastAPI error body: plain string errors just have
// message === detail, but callers that need to render a "use X instead"
// confirm button (currency mismatch) inspect `.detail` directly instead of
// re-parsing `.message`.
export class ApiError extends Error {
  detail: unknown;
  status: number;
  retryAfter: number | null;
  constructor(message: string, detail: unknown, status = 0, retryAfter: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.detail = detail;
    this.status = status;
    this.retryAfter = retryAfter;
  }
}

interface RequestOptions extends RequestInit {
  // Calls where the backend answers 401 for a wrong password or code (login,
  // second factor, re-authentication) must not bounce the user to /login.
  noAuthRedirect?: boolean;
}

// A 401 means there is no valid session: go to the login page and come back
// afterwards. A 403 (forbidden, or a refused Origin) never logs anyone out.
function redirectToLogin() {
  if (typeof window === "undefined" || window.location.pathname === "/login") return;
  const win = window as Window & { __redirecting?: boolean };
  if (win.__redirecting) return; // prevent multiple concurrent redirects
  win.__redirecting = true;
  const here = window.location.pathname + window.location.search;
  window.location.href = here === "/" ? "/login" : `/login?next=${encodeURIComponent(here)}`;
}

async function failure(res: Response): Promise<ApiError> {
  const body = await res.json().catch(() => ({}));
  const detail = body.detail;
  const message =
    typeof detail === "string"
      ? detail
      : detail && typeof detail === "object" && "message" in detail
      ? String((detail as { message: unknown }).message)
      : res.statusText;
  const retry = Number(res.headers.get("retry-after"));
  return new ApiError(message, detail, res.status, Number.isFinite(retry) && retry > 0 ? retry : null);
}

async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { noAuthRedirect, ...init } = options;
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(init.headers as Record<string, string>),
  };

  const res = await fetch(path, { ...init, headers, credentials: "same-origin" });

  if (res.status === 401 && !noAuthRedirect) {
    redirectToLogin();
    throw new ApiError("Session expired", null, 401);
  }

  if (!res.ok) throw await failure(res);

  if (res.status === 204) return undefined as T;
  return res.json();
}

// Multipart uploads: the browser sets the Content-Type with its boundary.
async function upload<T>(path: string, form: FormData, fallback: string): Promise<T> {
  const res = await fetch(path, { method: "POST", body: form, credentials: "same-origin" });
  if (res.status === 401) {
    redirectToLogin();
    throw new ApiError("Session expired", null, 401);
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : fallback);
  }
  return res.json() as Promise<T>;
}

export const api = {
  // Auth (cookie session, set and cleared by the backend)
  login: (email: string, password: string) =>
    request<{ status: "ok" | "totp_required" }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
      noAuthRedirect: true,
    }),
  totp: (code: { code: string } | { recovery_code: string }) =>
    request<{ status: "ok" }>("/api/auth/totp", {
      method: "POST",
      body: JSON.stringify(code),
      noAuthRedirect: true,
    }),
  me: () => request<Me>("/api/auth/me", { noAuthRedirect: true }),
  logout: () => request<void>("/api/auth/logout", { method: "POST", noAuthRedirect: true }),
  logoutAll: (revokeAgentKeys = false) =>
    request<void>("/api/auth/logout-all", {
      method: "POST",
      body: JSON.stringify({ revoke_agent_keys: revokeAgentKeys }),
    }),
  totpSetup: (password: string) =>
    request<TotpSetup>("/api/auth/totp/setup", {
      method: "POST", body: JSON.stringify({ password }), noAuthRedirect: true,
    }),
  totpEnable: (code: string) =>
    request<{ recovery_codes: string[] }>("/api/auth/totp/enable", {
      method: "POST", body: JSON.stringify({ code }), noAuthRedirect: true,
    }),
  totpDisable: (password: string, code: string) =>
    request<void>("/api/auth/totp/disable", {
      method: "POST", body: JSON.stringify({ password, code }), noAuthRedirect: true,
    }),

  // Agent keys (session auth only; the key itself is shown once on create)
  agentKeys: () => request<AgentKey[]>("/api/agent-keys"),
  createAgentKey: (data: {
    name: string; scope: AgentScope; password: string; code?: string; ingest_source?: string; expires_days?: number;
  }) =>
    request<AgentKeyCreated>("/api/agent-keys", { method: "POST", body: JSON.stringify(data) }),
  revokeAgentKey: (id: string) =>
    request<void>(`/api/agent-keys/${encodeURIComponent(id)}`, { method: "DELETE" }),

  // Dashboard
  overview: () => request<Overview>("/api/dashboard/overview"),
  portfolio: () => request<PortfolioSummary>("/api/dashboard/portfolio"),
  setAccountBalance: (accountId: string, balance: number) =>
    request<{ status: string }>(`/api/dashboard/accounts/${accountId}/set-balance`, {
      method: "POST",
      body: JSON.stringify({ balance }),
    }),
  portfolioHistory: (days = 90) => request<PortfolioSnapshot[]>(`/api/dashboard/portfolio/history?days=${days}`),
  portfolioValueTimeline: () => request<ValueTimelinePoint[]>("/api/dashboard/portfolio/value-timeline"),
  trade: (data: { symbol: string; type: string; quantity: number; price?: number; currency?: string; date?: string; fees?: number; deduct_from_cash?: boolean; confirm_currency?: boolean }) =>
    request<{ status: string; cash_balance?: number; symbol?: string; type?: string; quantity?: number; price?: number; currency?: string }>("/api/dashboard/portfolio/trade", { method: "POST", body: JSON.stringify(data) }),
  trades: (symbol?: string) =>
    request<Trade[]>(`/api/dashboard/portfolio/trades${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`),
  updatePosition: (id: string, data: { quantity?: number; avg_cost_price?: number }) =>
    request<{ status: string }>(`/api/dashboard/portfolio/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  deletePosition: (id: string) =>
    request<{ status: string }>(`/api/dashboard/portfolio/${id}`, { method: "DELETE" }),
  priceChart: (ticker: string, range = "1y") =>
    request<{ ticker: string; range: string; data: { date: string; close: number }[] }>(`/api/dashboard/portfolio/chart/${encodeURIComponent(ticker)}?range=${encodeURIComponent(range)}`),
  livePrices: () =>
    request<Record<string, { price: number; change: number; change_pct: number }>>("/api/dashboard/portfolio/live-prices"),
  stockTransactions: (symbol?: string) =>
    request<StockTransaction[]>(`/api/dashboard/portfolio/transactions${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`),

  // Public sharing
  publicPortfolioStatus: () => request<{ enabled: boolean; token: string | null }>("/api/dashboard/portfolio/public/status"),
  publicPortfolioToggle: () => request<{ enabled: boolean; token: string | null }>("/api/dashboard/portfolio/public/toggle", { method: "POST" }),
  publicPortfolio: (token: string) =>
    fetch(`/api/public/portfolio/${encodeURIComponent(token)}`).then(r => { if (!r.ok) throw new Error("Not found"); return r.json() as Promise<PublicPortfolio>; }),
  publicChart: (token: string, ticker: string, range = "1y") =>
    fetch(`/api/public/portfolio/${encodeURIComponent(token)}/chart/${encodeURIComponent(ticker)}?range=${encodeURIComponent(range)}`).then(r => { if (!r.ok) throw new Error("No data"); return r.json() as Promise<{ ticker: string; range: string; data: { date: string; close: number }[] }>; }),
  publicTrades: (token: string, symbol?: string) =>
    fetch(`/api/public/portfolio/${encodeURIComponent(token)}/trades${symbol ? `?symbol=${encodeURIComponent(symbol)}` : ""}`).then(r => { if (!r.ok) throw new Error("Not found"); return r.json() as Promise<Trade[]>; }),
  publicPortfolioHistory: (token: string, days = 365) =>
    fetch(`/api/public/portfolio/${encodeURIComponent(token)}/history?days=${days}`).then(r => { if (!r.ok) throw new Error("Not found"); return r.json() as Promise<PortfolioSnapshot[]>; }),
  publicValueTimeline: (token: string) =>
    fetch(`/api/public/portfolio/${encodeURIComponent(token)}/value-timeline`).then(r => { if (!r.ok) throw new Error("Not found"); return r.json() as Promise<ValueTimelinePoint[]>; }),
  publicLivePrices: (token: string) =>
    fetch(`/api/public/portfolio/${encodeURIComponent(token)}/live-prices`).then(r => { if (!r.ok) throw new Error("Not found"); return r.json() as Promise<Record<string, { price: number; change: number; change_pct: number }>>; }),

  // Transactions
  transactions: (params?: { category_id?: string; from_date?: string; to_date?: string; search?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams();
    if (params) Object.entries(params).forEach(([k, v]) => v !== undefined && qs.set(k, String(v)));
    return request<TransactionItem[]>(`/api/dashboard/transactions?${qs}`);
  },
  createTransaction: (data: CreateTransaction) =>
    request<TransactionItem>("/api/dashboard/transactions", { method: "POST", body: JSON.stringify(data) }),
  updateTransaction: (id: string, data: Partial<TransactionItem> & { apply_merchant_to_all?: boolean; apply_category_to_all?: boolean; description_filter?: string }) =>
    request<TransactionItem>(`/api/dashboard/transactions/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteTransaction: (id: string) =>
    request<{ status: string; id: string }>(`/api/dashboard/transactions/${id}`, { method: "DELETE" }),
  bulkDeleteTransactions: (ids: string[]) =>
    request<{ status: string; deleted: number }>("/api/dashboard/transactions/bulk-delete", {
      method: "POST", body: JSON.stringify({ transaction_ids: ids }),
    }),

  // Categories
  categories: () => request<Category[]>("/api/dashboard/categories"),
  createCategory: (data: { name: string; type: string; parent_id?: string }) =>
    request<Category>("/api/dashboard/categories", { method: "POST", body: JSON.stringify(data) }),

  // Budgets
  budgets: () => request<Budget[]>("/api/dashboard/budgets"),
  createBudget: (data: CreateBudget) =>
    request<Budget>("/api/dashboard/budgets", { method: "POST", body: JSON.stringify(data) }),
  /** Several budgets in one request, all or none. */
  createBudgets: (budgets: CreateBudget[]) =>
    request<Budget[]>("/api/dashboard/budgets/bulk", { method: "POST", body: JSON.stringify({ budgets }) }),
  /** The Undo of createBudgets. */
  deleteBudgets: (ids: string[]) =>
    request<{ status: string; deleted: number }>("/api/dashboard/budgets/bulk-delete", { method: "POST", body: JSON.stringify({ ids }) }),
  deleteBudget: (id: string) =>
    request<void>(`/api/dashboard/budgets/${id}`, { method: "DELETE" }),

  // Goals
  goals: () => request<SavingsGoal[]>("/api/dashboard/goals"),
  createGoal: (data: CreateGoal) =>
    request<SavingsGoal>("/api/dashboard/goals", { method: "POST", body: JSON.stringify(data) }),
  updateGoal: (id: string, data: Partial<SavingsGoal>) =>
    request<SavingsGoal>(`/api/dashboard/goals/${id}`, { method: "PATCH", body: JSON.stringify(data) }),

  // Milestones
  milestones: () => request<Milestone[]>("/api/dashboard/milestones"),
  createMilestone: (data: CreateMilestone) =>
    request<Milestone>("/api/dashboard/milestones", { method: "POST", body: JSON.stringify(data) }),

  // Recurring expenses (bills/subscriptions) + auto-detected suggestions
  recurring: () => request<RecurringExpense[]>("/api/dashboard/recurring"),
  detectedRecurring: () => request<RecurringSuggestion[]>("/api/dashboard/recurring/detected"),
  createRecurring: (data: CreateRecurringExpense) =>
    request<RecurringExpense>("/api/dashboard/recurring", { method: "POST", body: JSON.stringify(data) }),
  deleteRecurring: (id: string) =>
    request<{ status: string; id: string }>(`/api/dashboard/recurring/${id}`, { method: "DELETE" }),

  // Merchants (categorization rules)
  merchants: () => request<MerchantRule[]>("/api/dashboard/merchants"),
  createMerchant: (data: { name: string; patterns: string; default_category_id?: string }) =>
    request<MerchantRule>("/api/dashboard/merchants", { method: "POST", body: JSON.stringify(data) }),
  updateMerchant: (id: string, data: { name?: string; patterns?: string; default_category_id?: string }) =>
    request<MerchantRule>(`/api/dashboard/merchants/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  previewMerchant: (data: { patterns: string; default_category_id?: string }) =>
    request<MerchantPreview>("/api/dashboard/merchants/preview", { method: "POST", body: JSON.stringify(data) }),
  deleteMerchant: (id: string) =>
    request<void>(`/api/dashboard/merchants/${id}`, { method: "DELETE" }),

  // Categorize
  manualCategorize: (transactionId: string, categoryId: string) =>
    request<{ status: string }>("/api/dashboard/categorize/manual", {
      method: "POST", body: JSON.stringify({ transaction_id: transactionId, category_id: categoryId }),
    }),
  bulkManualCategorize: (transactionIds: string[], categoryId: string) =>
    request<{ status: string; updated: number }>("/api/dashboard/categorize/bulk-manual", {
      method: "POST", body: JSON.stringify({ transaction_ids: transactionIds, category_id: categoryId }),
    }),
  /** Undo of a bulk category change: each row back to its previous category, source and confidence. */
  restoreCategories: (rows: { transaction_id: string; category_id: string | null; category_source: string | null; category_confidence: number | null }[]) =>
    request<{ status: string; updated: number }>("/api/dashboard/categorize/restore", {
      method: "POST", body: JSON.stringify({ rows }),
    }),
  aiCategorize: (transactionIds: string[], customPrompt?: string) =>
    request<{ status: string; sent: number; categorized: number; results: { id: string; category_id: string | null; category_name: string; confidence: number }[] }>("/api/dashboard/categorize/ai", {
      method: "POST", body: JSON.stringify({ transaction_ids: transactionIds, custom_prompt: customPrompt }),
    }),

  // Import
  importFile: async (file: File, useAi = true) => {
    const form = new FormData();
    form.append("file", file);
    form.append("use_ai", String(useAi));
    return upload<ImportResult>("/api/import/csv", form, "Import failed");
  },

  // Generic CSV column-mapper (fallback for unrecognized formats, e.g. Cumulus exports)
  csvPreview: async (file: File) => {
    const form = new FormData();
    form.append("file", file);
    return upload<CsvPreview>("/api/import/csv/preview", form, "Preview failed");
  },
  csvMappedImport: async (
    file: File, accountId: string, mapping: ColumnMapping, useAi = true, saveAsProfileName?: string,
  ) => {
    const form = new FormData();
    form.append("file", file);
    form.append("account_id", accountId);
    form.append("mapping", JSON.stringify(mapping));
    form.append("use_ai", String(useAi));
    if (saveAsProfileName) form.append("save_as_profile_name", saveAsProfileName);
    return upload<ImportResult>("/api/import/csv/mapped", form, "Import failed");
  },
  importProfiles: () => request<ImportProfile[]>("/api/import/profiles"),
  createImportProfile: (data: { name: string; account_id?: string; mapping: ColumnMapping }) =>
    request<ImportProfile>("/api/import/profiles", { method: "POST", body: JSON.stringify(data) }),
  deleteImportProfile: (id: string) =>
    request<{ status: string; id: string }>(`/api/import/profiles/${id}`, { method: "DELETE" }),

  // Credit-card settlement patterns (Cumulus/Cembra auto-reset config)
  creditCardAccounts: () => request<CreditCardAccount[]>("/api/dashboard/accounts/credit-cards"),
  updateSettlementPatterns: (accountId: string, patterns: string[] | null) =>
    request<CreditCardAccount>(`/api/dashboard/accounts/${accountId}/settlement-patterns`, {
      method: "PATCH", body: JSON.stringify({ patterns }),
    }),

  // Stats
  monthlyStats: (year?: number, month?: number) => {
    const qs = new URLSearchParams();
    if (year) qs.set("year", String(year));
    if (month) qs.set("month", String(month));
    return request<MonthlyStats>(`/api/dashboard/stats/monthly?${qs}`);
  },
  yearlyStats: (year?: number) =>
    request<YearlyStats>(`/api/dashboard/stats/yearly${year ? `?year=${year}` : ""}`),

  // Settings
  getSettings: () => request<{ settings: Record<string, string>; groups: Record<string, { label: string; keys: string[] }> }>("/api/settings"),
  updateSettings: (settings: Record<string, string>) =>
    request<{ status: string; updated: string[] }>("/api/settings", { method: "PUT", body: JSON.stringify({ settings }) }),
  testAiCategorization: () =>
    request<AiTestResult>("/api/settings/ai/test", { method: "POST" }),

  // Sync
  syncMail: () => request<{ status: string; new_transactions: number; balance: number | null; errors: string[] }>("/api/sync/mail", { method: "POST" }),
  syncStatus: () => request<SyncStatus[]>("/api/sync/status"),


  // Symbol classification (equity/etf/index/..., used for grouping holdings)
  listClassifications: () => request<SymbolClassification[]>("/api/dashboard/portfolio/classifications"),
  setClassification: (symbol: string, assetType: AssetType) =>
    request<SymbolClassification>(`/api/dashboard/portfolio/classifications/${encodeURIComponent(symbol)}`, {
      method: "POST", body: JSON.stringify({ asset_type: assetType }),
    }),
  backfillClassifications: () =>
    request<{ created: number; skipped: number; total_symbols: number }>("/api/dashboard/portfolio/classifications/backfill", { method: "POST" }),

  // Watchlist: tracking only, no analysis/recommendations
  watchlist: () => request<WatchlistItem[]>("/api/dashboard/watchlist"),
  addWatchlistItem: (symbol: string) =>
    request<WatchlistItem>("/api/dashboard/watchlist", { method: "POST", body: JSON.stringify({ symbol }) }),
  removeWatchlistItem: (symbol: string) =>
    request<{ status: string }>(`/api/dashboard/watchlist/${encodeURIComponent(symbol)}`, { method: "DELETE" }),
};

// Re-export all types so existing imports from '@/lib/api' continue to work.
export * from "@/lib/types";

// The request helper, for API modules that live next to their screen.
export { request as apiRequest };

// ---- Accounts, portfolio detail, plan and statistics (refined screens) ------------------------
import type {
  AccountRow, AccountReconcile, TxRow, MonthSummary, HoldingDetail, HoldingRange, TradeUpdate,
  PortfolioView, ColoredCategory, SpendingByMonth, CategoryAverages, CategoryDetail, MerchantSpendingResponse, NetWorthSeries, LoanBaseline, LoanInputs, LoanResult, LoanScenario, Reserve, CardGapMonth,
} from "@/lib/finance-types";
import type { Trade as PortfolioTrade, TransactionSplitPart } from "@/lib/types";

export const screensApi = {
  accounts: () => request<AccountRow[]>("/api/dashboard/accounts"),
  cardGaps: () => request<CardGapMonth[]>("/api/dashboard/card-gaps"),
  reserve: () => request<Reserve>("/api/dashboard/reserve"),
  setReserveTarget: (target_months: number) =>
    request<Reserve>("/api/dashboard/reserve", { method: "PUT", body: JSON.stringify({ target_months }) }),
  loanBaseline: () => request<LoanBaseline>("/api/dashboard/loans/baseline"),
  loanCalc: (data: LoanInputs) =>
    request<LoanResult>("/api/dashboard/loans/calc", { method: "POST", body: JSON.stringify(data) }),
  loans: () => request<LoanScenario[]>("/api/dashboard/loans"),
  saveLoan: (data: LoanInputs & { name: string }, id?: string) =>
    request<LoanScenario>(id ? `/api/dashboard/loans/${encodeURIComponent(id)}` : "/api/dashboard/loans", {
      method: id ? "PUT" : "POST", body: JSON.stringify(data),
    }),
  deleteLoan: (id: string) => request<void>(`/api/dashboard/loans/${encodeURIComponent(id)}`, { method: "DELETE" }),
  setAccountValue: (accountId: string, value: number, date?: string) =>
    request<AccountRow>(`/api/dashboard/accounts/${encodeURIComponent(accountId)}/value`, {
      method: "POST", body: JSON.stringify(date ? { value, date } : { value }),
    }),
  transactionsFull: (limit: number, accountId?: string) =>
    request<TxRow[]>(`/api/dashboard/transactions?limit=${limit}${accountId ? `&account_id=${encodeURIComponent(accountId)}` : ""}`),
  monthSummary: () => request<MonthSummary>("/api/dashboard/month-summary"),
  reconcileStatus: (limit = 6) => request<AccountReconcile[]>(`/api/dashboard/accounts/reconcile-status?limit=${limit}`),
  /** Positions, plus the card of the holding the page opens on in the same response (one round trip). */
  portfolioView: (holding?: string | null) =>
    request<PortfolioView & { holding?: HoldingDetail | null }>(
      `/api/dashboard/portfolio?include_holding=true&range=1Y${holding ? `&holding=${encodeURIComponent(holding)}` : ""}`,
    ),
  holding: (symbol: string, range: HoldingRange) =>
    request<HoldingDetail>(`/api/dashboard/portfolio/holdings/${encodeURIComponent(symbol)}?range=${range}`),
  setCardSettlement: (cardId: string, bankAccountId: string | null) =>
    request<{ id: string; settlement_account_id: string | null }>(`/api/cards/${encodeURIComponent(cardId)}/settlement`, {
      method: "PUT", body: JSON.stringify({ settlement_account_id: bankAccountId }),
    }),
  updateTrade: (id: string, data: TradeUpdate) =>
    request<PortfolioTrade>(`/api/dashboard/portfolio/trades/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(data) }),
  deleteTrade: (id: string) =>
    request<{ status: string; id: string }>(`/api/dashboard/portfolio/trades/${encodeURIComponent(id)}`, { method: "DELETE" }),
  coloredCategories: () => request<ColoredCategory[]>("/api/dashboard/categories"),
  spendingByMonth: (months: number, level: "category" | "parent" = "category") =>
    request<SpendingByMonth>(`/api/dashboard/stats/spending-by-month?months=${months}&level=${level}`),
  netWorth: (days: number) => request<NetWorthSeries>(`/api/dashboard/stats/net-worth?days=${days}`),
  /** This month so far against the same day of earlier months (a fair pace). */
  monthPace: () => request<{ month: string; day: number; spent: number; usual: number | null; usual_months: number; vs_usual: number | null; vs_previous: number | null }>("/api/dashboard/stats/month-pace"),
  /** Running spending by day of the month: this month up to today and all of last month. */
  dailySpending: () => request<{ current: { month: string; points: { day: number; spent: number; total: number }[] }; previous: { month: string; points: { day: number; spent: number; total: number }[] } }>("/api/dashboard/stats/daily"),
  /** Average per month of every category over the last full months (3, 6, 12), spending or income. */
  categoryAverages: (months: number, kind: "expense" | "income" = "expense") =>
    request<CategoryAverages>(`/api/dashboard/stats/category-averages?months=${months}&kind=${kind}`),
  /** Spending per merchant over the last months (the running one included). */
  merchantSpending: (months: number, limit = 50) =>
    request<MerchantSpendingResponse>(`/api/dashboard/stats/merchants?months=${months}&limit=${limit}`),
  /** One category for its page: figures, a figure per month, receivers, children and budgets. */
  categoryDetail: (id: string, months = 12) =>
    request<CategoryDetail>(`/api/dashboard/stats/categories/${encodeURIComponent(id)}?months=${months}`),
  /** Budgets measured over one month ("YYYY-MM"), or the running period without it. */
  budgetsFor: (month?: string) => request<Budget[]>(`/api/dashboard/budgets${month ? `?month=${month}` : ""}`),
  updateBudget: (id: string, data: { name?: string; amount?: number; category_id?: string | null; period?: string; end_date?: string | null }) =>
    request<Budget>(`/api/dashboard/budgets/${encodeURIComponent(id)}`, { method: "PATCH", body: JSON.stringify(data) }),
  /** Move part of one budget to another in one step (both change or neither). */
  moveBudget: (data: { from_id: string; to_id: string; amount: number; month?: string }) =>
    request<Budget[]>("/api/dashboard/budgets/move", { method: "POST", body: JSON.stringify(data) }),
  /** Split a transaction: parts are positive and add up to its amount. */
  putSplits: (id: string, parts: { category_id: string; amount: number; note?: string }[]) =>
    request<TransactionSplitPart[]>(`/api/dashboard/transactions/${encodeURIComponent(id)}/splits`, { method: "PUT", body: JSON.stringify({ parts }) }),
  deleteSplits: (id: string) =>
    request<{ status: string; id: string }>(`/api/dashboard/transactions/${encodeURIComponent(id)}/splits`, { method: "DELETE" }),
};
