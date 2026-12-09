"use client";

import Link from "next/link";
import { usePrefetchOnIntent } from "@/hooks/prefetch";
import { UNCATEGORIZED_HREF, categoryHref } from "@/lib/category-averages";
import { cn } from "@/lib/utils";

/** The one way a category name opens its page, wherever the name is shown (lists, legends, budgets,
 *  widgets). A real link: keyboard focus, a visible hover and focus state, middle click. Without an id
 *  (a folded Other) it renders plain text so nothing looks clickable that is not. */
export function CategoryLink({
  categoryId,
  children,
  className,
  title,
  ...rest
}: {
  categoryId: string | null | undefined;
  children: React.ReactNode;
  className?: string;
  title?: string;
} & Omit<React.ComponentProps<"a">, "href" | "children" | "className" | "title" | "id">) {
  const intent = usePrefetchOnIntent();
  // "uncategorized" has no page; it opens the payments that have no category.
  const href = categoryId === "uncategorized" ? UNCATEGORIZED_HREF : categoryHref(categoryId);
  if (!href) return <span className={cn("min-w-0", className)}>{children}</span>;
  return (
    <Link
      href={href}
      title={title}
      {...intent(href)}
      {...rest}
      className={cn(
        "min-w-0 rounded-sm outline-none decoration-muted-foreground/60 underline-offset-4 hover:underline focus-visible:underline focus-visible:outline-2 focus-visible:outline-solid focus-visible:outline-offset-2 focus-visible:outline-ring",
        className,
      )}
    >
      {children}
    </Link>
  );
}
