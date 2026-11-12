"use client";

// Queries and mutations of the Settings, Categories and Import screens.

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { settingsApi } from "@/lib/settings-api";
import { queryKeys } from "@/hooks/queries";
import { screenKeys } from "@/hooks/use-screen-data";

export const settingsKeys = {
  sessions: () => ["settings", "sessions"] as const,
  accounts: () => ["settings", "accounts"] as const,
  cards: () => ["settings", "cards"] as const,
  syncStatus: () => ["settings", "sync-status"] as const,
  agentKeys: () => ["settings", "agent-keys"] as const,
};

export const useSessionsQuery = () => useQuery({ queryKey: settingsKeys.sessions(), queryFn: () => settingsApi.sessions() });
export const useSettingsAccountsQuery = () => useQuery({ queryKey: settingsKeys.accounts(), queryFn: () => settingsApi.accounts() });
export const useCardsQuery = () => useQuery({ queryKey: settingsKeys.cards(), queryFn: () => api.creditCardAccounts() });
export const useSyncStatusQuery = () => useQuery({ queryKey: settingsKeys.syncStatus(), queryFn: () => api.syncStatus() });
export const useAgentKeysQuery = () => useQuery({ queryKey: settingsKeys.agentKeys(), queryFn: () => api.agentKeys() });

export function useRevokeSession() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => settingsApi.revokeSession(id),
    onSuccess: () => qc.invalidateQueries({ queryKey: settingsKeys.sessions() }),
  });
}

export function useSaveSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (settings: Record<string, string>) => api.updateSettings(settings),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: queryKeys.settings() });
      qc.invalidateQueries({ queryKey: screenKeys.monthSummary() });
      qc.invalidateQueries({ queryKey: ["overview"] });
    },
  });
}

export function useClearSetting() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (key: string) => settingsApi.clearSetting(key),
    onSuccess: () => qc.invalidateQueries({ queryKey: queryKeys.settings() }),
  });
}

export function useSetCardAccount() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ cardId, accountId }: { cardId: string; accountId: string | null }) => settingsApi.setCardSettlementAccount(cardId, accountId),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: settingsKeys.accounts() });
      qc.invalidateQueries({ queryKey: ["accounts"] });
      qc.invalidateQueries({ queryKey: ["overview"] });
    },
  });
}

export function useSetCategoryColor() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ id, colorIndex }: { id: string; colorIndex: number }) => settingsApi.setCategoryColor(id, colorIndex),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["categories"] });
      qc.invalidateQueries({ queryKey: ["transactions"] });
    },
  });
}
