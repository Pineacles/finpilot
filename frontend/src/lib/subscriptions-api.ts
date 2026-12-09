import { apiRequest } from "@/lib/api";
import type { Subscription, SubscriptionDecision, SubscriptionsResponse } from "@/lib/subscriptions";

const base = "/api/dashboard/subscriptions";

export const subscriptionsApi = {
  list: () => apiRequest<SubscriptionsResponse>(base),
  decide: (b: { key: string; status: SubscriptionDecision; cancelled_on?: string }) =>
    apiRequest<Subscription>(`${base}/decision`, { method: "POST", body: JSON.stringify(b) }),
};
