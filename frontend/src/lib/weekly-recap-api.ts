import { apiRequest } from "@/lib/api";
import type { WeeklyRecap } from "@/lib/weekly-recap";

export const recapApi = { get: () => apiRequest<WeeklyRecap>("/api/dashboard/weekly-recap") };
