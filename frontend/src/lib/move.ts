// Pure logic of Move money (tested in move.test.mjs). No imports, so node --test runs it.

export interface MoveAccount {
  id: string;
  name: string;
  type: string;
  currency: string;
  balance: number;
}

/** Only bank and cash accounts take part (the API refuses cards, brokers and archived accounts). */
const MOVABLE = new Set(["bank", "cash"]);

export function movableAccounts<T extends MoveAccount>(accounts: T[]): T[] {
  return accounts.filter((a) => MOVABLE.has(a.type));
}

/** What can receive money from `fromId`: every other movable account in the same currency. */
export function destinations<T extends MoveAccount>(accounts: T[], fromId: string): T[] {
  const from = accounts.find((a) => a.id === fromId);
  if (!from) return [];
  return movableAccounts(accounts).filter((a) => a.id !== from.id && a.currency === from.currency);
}

/** A typed amount as a number of francs and cents: 1'250.50, 1250,5 and 1 250 are all fine. Null
 *  for anything that is not a positive amount with at most two decimals. */
export function parseAmount(text: string): number | null {
  const t = text.trim().replace(/['’\s]/g, "").replace(",", ".");
  if (!/^\d+(\.\d{1,2})?$/.test(t)) return null;
  const v = Number(t);
  return v > 0 && v < 1e12 ? v : null;
}

export interface MoveForm {
  from: string;
  to: string;
  amount: string;
  date: string;
  notes: string;
}

export interface MoveProblems {
  from?: string;
  to?: string;
  amount?: string;
  date?: string;
  notes?: string;
}

/** Field problems of the form; an empty object means it can be sent. */
export function moveProblems(form: MoveForm, accounts: MoveAccount[]): MoveProblems {
  const p: MoveProblems = {};
  if (!form.from) p.from = "Choose the account the money leaves.";
  if (!form.to) p.to = "Choose the account that receives it.";
  else if (form.to === form.from) p.to = "Choose two different accounts.";
  else if (form.from && !destinations(accounts, form.from).some((a) => a.id === form.to)) p.to = "Both accounts must use the same currency.";
  if (parseAmount(form.amount) === null) p.amount = "Enter an amount above zero, such as 150 or 150.50.";
  if (!/^\d{4}-\d{2}-\d{2}$/.test(form.date)) p.date = "Choose a date.";
  if (form.notes.length > 1000) p.notes = "Keep the note under 1000 characters.";
  return p;
}

/** A new random key for one submission. Reused while the form does not change, so a retry after a
 *  network error cannot move the money twice. */
export function newIdempotencyKey(): string {
  const c = globalThis.crypto;
  if (c && "randomUUID" in c) return c.randomUUID();
  return `m-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}
