"use client";

import { useCallback, useState } from "react";
import { Eye, Plus, X, Loader2 } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { CardHeading } from "@/components/fp/card-heading";
import { ChangeText } from "@/components/fp/change-pill";
import { amount } from "@/lib/format";
import { Input } from "@/components/ui/input";
import { LivePill } from "@/components/live-pill";
import { api, ApiError } from "@/lib/api";
import { useVisibleInterval } from "@/hooks/use-visible-interval";
import type { WatchlistItem } from "@/lib/types";

// Tracking only, deliberately no analysis, no buy/sell signal, no
// recommendations here. Just "what price is X at right now."
export function WatchlistCard() {
  const [items, setItems] = useState<WatchlistItem[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [symbolInput, setSymbolInput] = useState("");
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      const data = await api.watchlist();
      setItems(data);
    } catch {
      // keep last-known list rather than blanking it on a transient failure
    } finally {
      setLoaded(true);
    }
  }, []);

  const live = useVisibleInterval(load, 30000);

  const handleAdd = async () => {
    const symbol = symbolInput.trim().toUpperCase();
    if (!symbol) return;
    setAdding(true);
    setError("");
    try {
      const item = await api.addWatchlistItem(symbol);
      setItems((prev) => [...prev, item]);
      setSymbolInput("");
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Could not add symbol");
    } finally {
      setAdding(false);
    }
  };

  const handleRemove = async (symbol: string) => {
    setItems((prev) => prev.filter((i) => i.symbol !== symbol));
    try {
      await api.removeWatchlistItem(symbol);
    } catch {
      load(); // resync on failure rather than leaving an inconsistent optimistic state
    }
  };

  return (
    <Card>
      <CardHeading
        icon={Eye}
        kind="invest"
        title="Watchlist"
        description="Tracking only, no recommendations."
        action={<LivePill live={live} />}
      />
      <CardContent className="flex flex-col gap-3">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void handleAdd();
          }}
        >
          <Input
            value={symbolInput}
            onChange={(e) => setSymbolInput(e.target.value)}
            placeholder="Add a ticker, for example NVDA…"
            aria-label="Ticker to watch"
            autoCapitalize="characters"
          />
          <Button type="submit" size="icon" aria-label="Add to watchlist" disabled={adding || !symbolInput.trim()}>
            {adding ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Plus aria-hidden="true" />}
          </Button>
        </form>
        {error && (
          <p role="alert" className="type-meta text-destructive">
            {error}
          </p>
        )}
        {!loaded ? (
          <p className="type-meta text-muted-foreground" role="status">Loading…</p>
        ) : items.length === 0 ? (
          <p className="type-meta py-3 text-center text-muted-foreground">Nothing watched yet. Add a ticker above.</p>
        ) : (
          <ul className="flex max-h-[260px] flex-col overflow-y-auto">
            {items.map((item) => (
              <li key={item.id} className="group flex min-h-[52px] items-center justify-between gap-3 border-t border-border/60 first:border-t-0">
                <div className="min-w-0">
                  <p className="mono text-[13.5px] font-semibold">{item.symbol}</p>
                  <p className="type-caption max-w-[220px] truncate text-muted-foreground" translate="no">{item.name || "-"}</p>
                </div>
                <div className="flex items-center gap-2">
                  {item.quote_unavailable || item.price == null ? (
                    <span className="type-caption text-muted-foreground">No quote</span>
                  ) : (
                    <div className="flex flex-col items-end">
                      <p className="text-[14px] font-[640] tabular-nums">
                        {amount(item.price)} <span className="type-caption text-muted-foreground">{item.currency}</span>
                      </p>
                      <ChangeText fraction={(item.change_pct ?? 0) / 100} className="text-[12px]" />
                    </div>
                  )}
                  <Button variant="ghost" size="icon" aria-label={`Remove ${item.symbol}`} onClick={() => handleRemove(item.symbol)}>
                    <X aria-hidden="true" />
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}
