"use client";

import { usePathname } from "next/navigation";
import { Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { phoneTitleFor, titleFor } from "@/lib/nav";
import { useAddSheet } from "@/components/shell/add-sheet";
import { UserMenuButton } from "@/components/shell/user-menu";

/** Page title: large title on the phone (with the account menu on Home), h1 on desktop with the
 *  primary Add button. Renders nothing for routes without a title. */
export function PageHeader() {
  const pathname = usePathname();
  const desktop = titleFor(pathname);
  const phone = phoneTitleFor(pathname);
  const { openAdd } = useAddSheet();
  if (!desktop || !phone) return null;
  return (
    <header className="mb-5 flex items-center justify-between gap-3 md:mb-6">
      <h1 className="type-large-title md:type-title">
        <span className="md:hidden">{phone}</span>
        <span className="hidden md:inline">{desktop}</span>
      </h1>
      <div className="flex items-center gap-2">
        {pathname === "/" && <UserMenuButton className="flex size-11 items-center justify-center rounded-full outline-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring md:hidden" />}
        <Button onClick={openAdd} className="max-md:hidden">
          <Plus data-icon="inline-start" aria-hidden="true" />
          Add
        </Button>
      </div>
    </header>
  );
}
