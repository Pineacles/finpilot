import { ApiError, apiRequest } from "@/lib/api";
import type { ParsedBill, QrBill } from "@/lib/qr-bills";

const base = "/api/dashboard/qr-bills";
const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

/** The server's refusal of an invalid bill carries the parsed bill with its issues. */
export function invalidBillOf(e: unknown): ParsedBill | null {
  if (e instanceof ApiError && e.status === 422 && e.detail && typeof e.detail === "object" && "issues" in e.detail) return e.detail as ParsedBill;
  return null;
}

export const qrBillsApi = {
  parse: (payload: string) => apiRequest<ParsedBill>(`${base}/parse`, json("POST", { payload })),
  /** A photo, screenshot or PDF: decoded on the server in a sandbox, nothing leaves the machine. */
  scan: async (file: File): Promise<{ bills: ParsedBill[] }> => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(`${base}/scan`, { method: "POST", body: form, credentials: "same-origin" });
    if (res.status === 401) {
      window.location.assign("/login?next=/bills");
      throw new ApiError("Session expired", null, 401);
    }
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new ApiError(typeof body.detail === "string" ? body.detail : "The file could not be read.", body.detail, res.status);
    return body;
  },
  list: () => apiRequest<QrBill[]>(base),
  create: (payload: string, due_date: string | null) => apiRequest<QrBill>(base, json("POST", { payload, due_date })),
  update: (id: string, b: { status?: "open" | "paid"; due_date?: string; clear_due_date?: boolean }) =>
    apiRequest<QrBill>(`${base}/${encodeURIComponent(id)}`, json("PATCH", b)),
  remove: (id: string) => apiRequest<void>(`${base}/${encodeURIComponent(id)}`, { method: "DELETE" }),
};
