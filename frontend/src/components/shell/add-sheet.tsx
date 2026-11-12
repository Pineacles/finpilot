"use client";

import Link from "next/link";
import { createContext, useCallback, useContext, useMemo, useState } from "react";
import { ArrowLeftRight, FilePlus2, PenLine, type LucideIcon } from "lucide-react";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Drawer, DrawerContent, DrawerDescription, DrawerHeader, DrawerTitle } from "@/components/ui/drawer";
import { useIsMobile } from "@/hooks/use-mobile";
import { IconChip } from "@/components/fp/card-heading";

// The "Add or import" sheet (DESIGN.md sections 6 and 7): Dialog on desktop, Drawer on the phone.
// Each row is a link. Add by hand and Import a statement open the existing flows on
// /transactions through ?add=1 (see useQueryFlag); Import a statement opens /import; Move money goes to /move, a
// placeholder the money-movement package fills.

export interface AddOption {
  href: string;
  title: string;
  description: string;
  icon: LucideIcon;
}

export const ADD_OPTIONS: readonly AddOption[] = [
  { href: "/transactions?add=1", title: "Add by hand", description: "Record one transaction", icon: PenLine },
  { href: "/import", title: "Import a statement", description: "CSV, XML or PDF from your bank or card", icon: FilePlus2 },
  { href: "/move", title: "Move money", description: "Between your own accounts", icon: ArrowLeftRight },
];

interface AddSheetContextValue {
  open: boolean;
  setOpen: (open: boolean) => void;
  openAdd: () => void;
}

const AddSheetContext = createContext<AddSheetContextValue | null>(null);

/** Open the sheet from anywhere under the shell: `const { openAdd } = useAddSheet()`. */
export function useAddSheet(): AddSheetContextValue {
  const ctx = useContext(AddSheetContext);
  if (!ctx) throw new Error("useAddSheet must be used inside AddSheetProvider");
  return ctx;
}

function Options({ onPick }: { onPick: () => void }) {
  return (
    <ul className="flex flex-col gap-1">
      {ADD_OPTIONS.map(({ href, title, description, icon }) => (
        <li key={href}>
          <Link
            href={href}
            onClick={onPick}
            className="flex min-h-14 items-center gap-3 rounded-lg px-2 py-2 transition-colors duration-120 hover:bg-muted focus-visible:bg-muted"
          >
            <IconChip icon={icon} className="size-10 rounded-[11px]" />
            <span className="flex min-w-0 flex-col">
              <span className="text-[14px] font-[600] text-foreground">{title}</span>
              <span className="type-meta text-muted-foreground">{description}</span>
            </span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

function AddSheet({ open, setOpen }: { open: boolean; setOpen: (open: boolean) => void }) {
  const isMobile = useIsMobile();
  const close = () => setOpen(false);
  if (isMobile) {
    return (
      <Drawer open={open} onOpenChange={setOpen}>
        <DrawerContent>
          <DrawerHeader>
            <DrawerTitle>Add or import</DrawerTitle>
            <DrawerDescription>Choose what to add.</DrawerDescription>
          </DrawerHeader>
          <div className="px-4 pb-[calc(16px+env(safe-area-inset-bottom))]">
            <Options onPick={close} />
          </div>
        </DrawerContent>
      </Drawer>
    );
  }
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Add or import</DialogTitle>
          <DialogDescription>Choose what to add.</DialogDescription>
        </DialogHeader>
        <Options onPick={close} />
      </DialogContent>
    </Dialog>
  );
}

export function AddSheetProvider({ children }: { children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  const openAdd = useCallback(() => setOpen(true), []);
  const value = useMemo(() => ({ open, setOpen, openAdd }), [open, openAdd]);
  return (
    <AddSheetContext.Provider value={value}>
      {children}
      <AddSheet open={open} setOpen={setOpen} />
    </AddSheetContext.Provider>
  );
}
