"use client";

import { useId, type ComponentProps } from "react";
import type { LucideIcon } from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { CardHeading } from "@/components/fp/card-heading";
import { cn } from "@/lib/utils";

/** A settings card with an anchor id (the overview links to /settings#planning). */
export function SettingsCard({
  id, icon, title, description, action, children, className,
}: {
  id: string;
  icon: LucideIcon;
  title: string;
  description?: React.ReactNode;
  action?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <Card id={id} className={cn("scroll-mt-6", className)} aria-labelledby={`${id}-title`}>
      <CardHeading icon={icon} title={<span id={`${id}-title`}>{title}</span>} description={description} action={action} />
      <CardContent className="flex flex-col gap-4">{children}</CardContent>
    </Card>
  );
}

export const selectClass =
  "h-11 w-full rounded-lg border border-input bg-card px-3 text-base outline-none focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/25 md:h-10 md:text-sm";

/** Label above a control; `hint` sits below and is tied to the control for screen readers. */
export function Field({
  label, hint, error, children, className,
}: {
  label: string;
  hint?: React.ReactNode;
  error?: string | null;
  children: (props: { id: string; "aria-describedby"?: string; "aria-invalid"?: boolean }) => React.ReactNode;
  className?: string;
}) {
  const id = useId();
  const noteId = `${id}-note`;
  const note = error ?? hint;
  return (
    <div className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <label htmlFor={id} className="text-[13px] font-semibold">{label}</label>
      {children({ id, "aria-describedby": note ? noteId : undefined, "aria-invalid": error ? true : undefined })}
      {note && <p id={noteId} className={cn("type-meta", error ? "text-loss" : "text-muted-foreground")}>{note}</p>}
    </div>
  );
}

/** A secret setting. The API returns a mask for a stored secret; it is never shown. The field
 *  only says Set or Not set and takes a replacement (empty keeps the stored value). */
export function SecretField({
  label, isSet, value, onChange, placeholder, onRemove, hint,
}: {
  label: string;
  isSet: boolean;
  value: string;
  onChange: (v: string) => void;
  placeholder?: string;
  onRemove?: () => void;
  hint?: React.ReactNode;
}) {
  return (
    <Field label={label} hint={hint}>
      {(p) => (
        <div className="flex items-center gap-2">
          <Input
            {...p}
            type="password"
            autoComplete="new-password"
            value={value}
            onChange={(e) => onChange(e.target.value)}
            placeholder={isSet ? "Enter a new value to replace it" : placeholder}
          />
          <Badge variant={isSet ? "ok" : "secondary"} className="shrink-0">{isSet ? "Set" : "Not set"}</Badge>
          {isSet && onRemove && (
            <button type="button" onClick={onRemove} className="min-h-11 shrink-0 px-1 text-[13px] font-medium text-loss hover:underline md:min-h-0">
              Remove
            </button>
          )}
        </div>
      )}
    </Field>
  );
}

export function TextInput(props: ComponentProps<typeof Input>) {
  return <Input {...props} />;
}

/** The API masks a stored secret with eight asterisks. */
export const SECRET_MASK = "********";
export const isStoredSecret = (v: string | undefined) => !!v && v.length > 0;
