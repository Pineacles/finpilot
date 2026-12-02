// Pure helpers for the loan scenario form. No imports, so node --test runs it.

export interface LoanForm {
  name: string;
  price: string;
  down: string;
  rate: string;
  term: string;
  insurance: string;
  fuel: string;
  tax: string;
  maintenance: string;
  current: string;
  salary: string;
  spending: string;
}

export const EMPTY_LOAN_FORM: LoanForm = {
  name: "", price: "", down: "", rate: "", term: "60", insurance: "", fuel: "", tax: "", maintenance: "", current: "", salary: "", spending: "",
};

/** "1'250,50" or "1250.5" becomes a number; empty or unreadable becomes null. */
export function parseNumber(text: string): number | null {
  const t = text.replace(/['’\s]/g, "").replace(",", ".");
  if (t === "") return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}

/** The request body, or null while the form cannot be calculated (no price, no term, a bad number). */
export function formToInputs(f: LoanForm) {
  const price = parseNumber(f.price);
  const term = parseNumber(f.term);
  if (price === null || price <= 0 || term === null || !Number.isInteger(term) || term < 1 || term > 360) return null;
  const down = parseNumber(f.down) ?? 0;
  if (down < 0 || down > price) return null;
  const nums = [f.rate, f.insurance, f.fuel, f.tax, f.maintenance, f.current, f.salary, f.spending].map((t) => (t.trim() === "" ? 0 : parseNumber(t)));
  if (nums.some((n) => n === null || n < 0)) return null;
  const rate = parseNumber(f.rate) ?? 0;
  if (rate > 100) return null;
  return {
    price,
    down_payment: down,
    interest_pct: rate,
    term_months: term,
    insurance_monthly: parseNumber(f.insurance) ?? 0,
    fuel_monthly: parseNumber(f.fuel) ?? 0,
    tax_yearly: parseNumber(f.tax) ?? 0,
    maintenance_monthly: parseNumber(f.maintenance) ?? 0,
    current_car_monthly: parseNumber(f.current),
    net_salary_monthly: parseNumber(f.salary),
    spending_monthly: parseNumber(f.spending),
  };
}

const str = (n: number | null | undefined) => (n === null || n === undefined ? "" : String(n));

export function inputsToForm(name: string, i: ReturnType<typeof formToInputs> & object): LoanForm {
  return {
    name,
    price: str(i.price),
    down: i.down_payment ? str(i.down_payment) : "",
    rate: i.interest_pct ? str(i.interest_pct) : "",
    term: str(i.term_months),
    insurance: i.insurance_monthly ? str(i.insurance_monthly) : "",
    fuel: i.fuel_monthly ? str(i.fuel_monthly) : "",
    tax: i.tax_yearly ? str(i.tax_yearly) : "",
    maintenance: i.maintenance_monthly ? str(i.maintenance_monthly) : "",
    current: str(i.current_car_monthly),
    salary: str(i.net_salary_monthly),
    spending: str(i.spending_monthly),
  };
}

/** The plain sentence under the credit check. `fmt` formats a CHF amount. */
export function creditCheckSentence(r: { credit_check_passes: boolean; needed_capacity: number; capacity_gap: number; free_before: number }, fmt: (v: number) => string): string {
  if (r.needed_capacity <= 0) return "Nothing is financed, so there is nothing to check.";
  if (r.credit_check_passes) {
    return `Passes: CHF ${fmt(r.needed_capacity)} a month is needed to repay within 36 months, and CHF ${fmt(r.free_before)} is free today.`;
  }
  return `Does not pass: CHF ${fmt(r.needed_capacity)} a month is needed to repay within 36 months, but only CHF ${fmt(Math.max(r.free_before, 0))} is free today (CHF ${fmt(r.capacity_gap)} short).`;
}
