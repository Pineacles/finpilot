// API calls of the Settings, Categories, Rules and Import screens (P6-05). They go through the
// same request helper as api.ts, so errors, cookies and the login redirect behave the same.

import { apiRequest } from "@/lib/api";
import type { ToneCategory } from "@/lib/types";

export interface SessionInfo {
  id: string;
  created_at: string;
  last_seen_at: string;
  user_agent: string | null;
  ip: string | null;
  current: boolean;
}

/** The fields of GET /api/dashboard/accounts these screens need. */
export interface AccountLite {
  id: string;
  name: string;
  type: string;
  currency: string;
  settlement_account_id: string | null;
}

export interface PreviewStatement {
  part_index: number;
  ok: boolean;
  error: string | null;
  account_id: string | null;
  would_create_account: boolean;
  period_start: string | null;
  period_end: string | null;
  rows_total: number;
  would_add: number;
  would_merge_into_pending: number;
  would_skip_duplicate: number;
  would_flag_for_review: number;
  would_void_pending: number;
  reconciliation: string;
  reconciliation_diff: number | string | null;
  review_reasons: string[];
  warnings: string[];
}

export interface StatementPreview {
  dry_run: true;
  filename: string;
  connector: string;
  format: string;
  duplicate_file: boolean;
  recognized: boolean;
  statements: PreviewStatement[];
}

export interface StatementReport {
  part_index: number;
  status: string;
  batch_id: string | null;
  account_id: string | null;
  period_start: string | null;
  period_end: string | null;
  rows_total: number;
  rows_inserted: number;
  rows_merged: number;
  rows_duplicate: number;
  rows_failed: number;
  reconciliation: string;
  reconciliation_diff: number | string | null;
  needs_review: boolean;
  review_reasons: string[];
  warnings: string[];
  error: string | null;
}

export interface ImportReport {
  duplicate_file: boolean;
  filename: string;
  connector: string;
  statements: StatementReport[];
}

function statementForm(file: File, accountId: string): FormData {
  const form = new FormData();
  form.append("file", file);
  if (accountId) form.append("account_id", accountId);
  return form;
}

// apiRequest sets a JSON content type; a multipart body needs the browser's own boundary, so
// uploads use fetch directly and map errors the same way.
async function postForm<T>(path: string, form: FormData): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, { method: "POST", body: form, credentials: "same-origin" });
  } catch {
    throw new Error("The server could not be reached.");
  }
  if (res.status === 401) throw new Error("Your session expired. Sign in again and retry.");
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const detail = body.detail;
    throw new Error(typeof detail === "string" ? detail : res.status === 413 ? "The file is too large." : "The request failed.");
  }
  return res.json() as Promise<T>;
}

export const settingsApi = {
  sessions: () => apiRequest<SessionInfo[]>("/api/auth/sessions"),
  revokeSession: (id: string) => apiRequest<void>(`/api/auth/sessions/${encodeURIComponent(id)}`, { method: "DELETE" }),
  accounts: () => apiRequest<AccountLite[]>("/api/dashboard/accounts"),
  // Re-authentication: a wrong password or code answers 401 and must not bounce to /login.
  changePassword: (currentPassword: string, newPassword: string, code?: string) =>
    apiRequest<void>("/api/auth/password", {
      method: "POST", noAuthRedirect: true,
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword, ...(code ? { code } : {}) }),
    }),
  newRecoveryCodes: (password: string, code: string) =>
    apiRequest<{ recovery_codes: string[] }>("/api/auth/recovery-codes", {
      method: "POST", noAuthRedirect: true, body: JSON.stringify({ password, code }),
    }),
  setCardSettlementAccount: (cardId: string, accountId: string | null) =>
    apiRequest<unknown>(`/api/cards/${encodeURIComponent(cardId)}/settlement`, {
      method: "PUT", body: JSON.stringify({ settlement_account_id: accountId }),
    }),
  clearSetting: (key: string) => apiRequest<unknown>(`/api/settings/${encodeURIComponent(key)}`, { method: "DELETE" }),
  setCategoryColor: (id: string, colorIndex: number) =>
    apiRequest<ToneCategory>(`/api/dashboard/categories/${encodeURIComponent(id)}`, {
      method: "PATCH", body: JSON.stringify({ color_index: colorIndex }),
    }),
  previewStatement: (file: File, accountId: string) => postForm<StatementPreview>("/api/imports/preview", statementForm(file, accountId)),
  importStatement: (file: File, accountId: string) => postForm<ImportReport>("/api/imports", statementForm(file, accountId)),
};

