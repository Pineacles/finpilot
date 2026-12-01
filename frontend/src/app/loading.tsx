"use client";

import { usePathname } from "next/navigation";
import { OverviewSkeleton } from "@/components/fp/page-skeletons";

/** Shown while a route without its own loading.tsx loads: the overview's shape on Home, nothing on
 *  the login and public pages (they have no app shell around them). */
export default function Loading() {
  const pathname = usePathname();
  if (pathname !== "/") return null;
  return <OverviewSkeleton delay={0} />;
}
