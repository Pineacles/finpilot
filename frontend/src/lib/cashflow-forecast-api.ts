import { apiRequest } from "@/lib/api";
import type { CashFlowForecast } from "@/lib/cashflow-forecast";

export const forecastApi = {
  get: () => apiRequest<CashFlowForecast>("/api/dashboard/cashflow/forecast?days=90"),
};
