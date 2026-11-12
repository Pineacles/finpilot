// API calls of Move money. Same request helper as the other screens.

import { apiRequest } from "@/lib/api";
import type { TxRow } from "@/lib/finance-types";

export interface TransferInput {
  from_account_id: string;
  to_account_id: string;
  amount: number;
  date: string;
  notes?: string;
}

export interface Transfer {
  /** The id of the outgoing leg: the handle for undo. */
  id: string;
  /** False when a repeat of the same Idempotency-Key returned the existing transfer. */
  created: boolean;
  out_leg: TxRow;
  in_leg: TxRow;
}

export const moveApi = {
  create: (input: TransferInput, idempotencyKey: string) =>
    apiRequest<Transfer>("/api/transfers", {
      method: "POST",
      headers: { "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(input),
    }),
  undo: (id: string) => apiRequest<void>(`/api/transfers/${encodeURIComponent(id)}`, { method: "DELETE" }),
};
