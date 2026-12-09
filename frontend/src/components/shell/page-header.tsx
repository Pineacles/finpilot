"use client";

import { usePathname } from "next/navigation";
import Link from "next/link";
import { ChevronLeft, Plus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { phoneTitleFor, titleFor } from "@/lib/nav";
import { useAddSheet } from "@/components/shell/add-sheet";
import { UserMenuButton } from "@/components/shell/user-menu";
import { useHeaderSlots } from "@/components/shell/page-actions";

/** One compact row per page: the title (large on the phone), an optional short note beside it, then
 *  the page's own actions and, unless the page brings its own primary action, the general Add.
 *  The first card starts right below. Renders nothing for routes without a title. */
export function PageHeader() {
  const pathname = usePathname();
  const desktop = titleFor(pathname);
  const phone = phoneTitleFor(pathname);
  const { openAdd } = useAddSheet();
  const { setActions, setMeta, ownPrimary, title } = useHeaderSlots();
  if (!desktop || !phone) return null;
  return (
    <header className="mb-4 flex min-h-11 flex-wrap items-center justify-between gap-x-4 gap-y-2 md:mb-5">
      <div className="flex min-w-0 flex-col gap-0.5">
        {title?.back && (
          <Link href={title.back.href} className="-ml-1 flex min-h-8 w-fit items-center gap-1 rounded-md px-1 text-[13.5px] font-medium text-muted-foreground outline-none hover:text-foreground focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-ring">
            <ChevronLeft className="size-4" aria-hidden="true" />{title.back.label}
          </Link>
        )}
      <div className="flex min-w-0 items-baseline gap-x-3 gap-y-0.5 max-md:flex-col">
        <h1 className="type-large-title break-words md:type-title" translate={title ? "no" : undefined}>
          {title ? title.text : (<><span className="md:hidden">{phone}</span><span className="hidden md:inline">{desktop}</span></>)}
        </h1>
        {/* On the overview the date line is always there, so the header does not grow by a line when the
            date is put into it after the first paint. */}
        <div ref={setMeta} className={cn("text-[15px] font-medium text-muted-foreground", pathname === "/" ? "min-h-[23px]" : "empty:hidden")} />
      </div>
      </div>
      <div className="flex items-center gap-2">
        <div ref={setActions} className="flex items-center gap-2 empty:hidden" />
        {pathname === "/" && <UserMenuButton className="flex size-11 items-center justify-center rounded-full outline-none focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring md:hidden" />}
        {!ownPrimary && (
          <Button onClick={openAdd} className="max-md:hidden">
            <Plus data-icon="inline-start" aria-hidden="true" />
            Add
          </Button>
        )}
      </div>
    </header>
  );
}
