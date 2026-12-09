import { apiRequest } from "@/lib/api";
import type { AccountRow } from "@/lib/finance-types";

/** Add a bank or cash account by hand (the first-run guide). */
export const createAccount = (data: { name: string; kind: "bank" | "cash"; currency?: string; opening_balance?: string }) =>
  apiRequest<AccountRow>("/api/dashboard/accounts", { method: "POST", body: JSON.stringify(data) });
