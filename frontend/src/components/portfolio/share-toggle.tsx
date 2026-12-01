"use client";

import { useEffect, useState } from "react";
import { Globe, Link2, ClipboardCheck } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

/** Public-share switch and copy-link button for the portfolio toolbar. Off by default. */
export function ShareToggle() {
  const [enabled, setEnabled] = useState(false);
  const [token, setToken] = useState<string | null>(null);
  const [toggling, setToggling] = useState(false);
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    api.publicPortfolioStatus().then((s) => { setEnabled(s.enabled); setToken(s.token); }).catch(() => {});
  }, []);

  const toggle = async () => {
    setToggling(true);
    setFailed(false);
    try {
      const r = await api.publicPortfolioToggle();
      setEnabled(r.enabled);
      setToken(r.token);
      setCopied(false);
    } catch {
      setFailed(true);
    } finally {
      setToggling(false);
    }
  };

  return (
    <div className="flex items-center gap-2">
      <button
        type="button"
        role="switch"
        aria-checked={enabled}
        aria-label="Share the portfolio through a public link"
        disabled={toggling}
        onClick={toggle}
        className="group relative grid h-11 w-14 place-items-center outline-none md:h-8 md:w-12"
      >
        <span className={cn("h-7 w-12 rounded-full transition-colors duration-200 group-focus-visible:outline-2 group-focus-visible:outline-offset-2 group-focus-visible:outline-ring md:h-6 md:w-10", enabled ? "bg-primary" : "bg-control-track")} />
        <span className={cn("absolute left-[7px] size-5 rounded-full bg-switch-knob shadow-[0_1px_3px_rgb(0_0_0/.3)] transition-transform duration-200 motion-reduce:transition-none md:left-[5px] md:size-[18px]", enabled ? "translate-x-5 md:translate-x-4" : "translate-x-0")} />
      </button>
      <Globe className={cn("size-4 max-md:hidden", enabled ? "text-accent-foreground" : "text-muted-foreground")} aria-hidden="true" />
      <span className="type-meta text-muted-foreground max-lg:sr-only">{enabled ? "Public link on" : "Public link off"}</span>
      {failed && <span role="alert" className="type-caption text-destructive">Could not change it.</span>}
      {enabled && token && (
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            void navigator.clipboard.writeText(`${window.location.origin}/p/${token}`);
            setCopied(true);
            setTimeout(() => setCopied(false), 2000);
          }}
        >
          {copied ? <ClipboardCheck data-icon="inline-start" className="text-gain" aria-hidden="true" /> : <Link2 data-icon="inline-start" aria-hidden="true" />}
          {copied ? "Copied" : "Copy link"}
        </Button>
      )}
    </div>
  );
}
