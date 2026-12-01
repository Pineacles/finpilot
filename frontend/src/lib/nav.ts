import {
  BarChart3,
  CircleUser,
  Home,
  Landmark,
  LayoutDashboard,
  ListChecks,
  ListTree,
  PiggyBank,
  Plane,
  Tags,
  Settings,
  TrendingUp,
  ArrowLeftRight,
  type LucideIcon,
} from "lucide-react";

// Navigation (DESIGN.md section 6). One source for the desktop sidebar, the phone tab bar and
// the page titles. `match` lists the path prefixes that make an item active.

export interface NavItem {
  href: string;
  label: string;
  icon: LucideIcon;
  match: readonly string[];
  /** Shows the review count badge. */
  badge?: "review";
}

export const DESKTOP_NAV: readonly NavItem[] = [
  { href: "/", label: "Overview", icon: LayoutDashboard, match: ["/"] },
  { href: "/transactions", label: "Activity", icon: ArrowLeftRight, match: ["/transactions"] },
  { href: "/review", label: "Review", icon: ListChecks, match: ["/review"], badge: "review" },
  { href: "/accounts", label: "Accounts", icon: Landmark, match: ["/accounts"] },
  { href: "/portfolio", label: "Portfolio", icon: TrendingUp, match: ["/portfolio"] },
  { href: "/budgets", label: "Budgets and goals", icon: PiggyBank, match: ["/budgets", "/goals"] },
  { href: "/stats", label: "Statistics", icon: BarChart3, match: ["/stats"] },
];

/** The phone tab bar: Home, Activity, (centre Add), Invest, Plan. Plan holds Budgets, Goals and Statistics. */
export const TAB_NAV: readonly NavItem[] = [
  { href: "/", label: "Home", icon: Home, match: ["/"] },
  { href: "/transactions", label: "Activity", icon: ArrowLeftRight, match: ["/transactions", "/review"], badge: "review" },
  { href: "/portfolio", label: "Invest", icon: TrendingUp, match: ["/portfolio"] },
  { href: "/budgets", label: "Plan", icon: PiggyBank, match: ["/budgets", "/goals", "/stats"] },
];

export const SETTINGS_ITEM: NavItem = { href: "/settings", label: "Settings", icon: Settings, match: ["/settings"] };

/** Categories and Rules live under Settings. Their routes are unchanged. */
export const SETTINGS_NAV: readonly NavItem[] = [
  SETTINGS_ITEM,
  { href: "/categories", label: "Categories", icon: ListTree, match: ["/categories"] },
  { href: "/merchants", label: "Rules", icon: CircleUser, match: ["/merchants"] },
  { href: "/names", label: "Names", icon: Tags, match: ["/names"] },
  { href: "/trips", label: "Trips", icon: Plane, match: ["/trips"] },
];

export function isActive(pathname: string, item: Pick<NavItem, "match">): boolean {
  return item.match.some((m) => (m === "/" ? pathname === "/" : pathname === m || pathname.startsWith(`${m}/`)));
}

/** Page titles by route. Unknown routes get no header. */
export const PAGE_TITLES: Record<string, string> = {
  "/": "Overview",
  "/transactions": "Activity",
  "/review": "Review",
  "/accounts": "Accounts",
  "/portfolio": "Portfolio",
  "/budgets": "Budgets and goals",
  "/goals": "Budgets and goals",
  "/stats": "Statistics",
  "/settings": "Settings",
  "/categories": "Settings",
  "/merchants": "Settings",
  "/names": "Check names",
  "/trips": "Trips",
  "/share": "Shared file",
  "/import": "Import a statement",
  "/move": "Move money",
};

export function titleFor(pathname: string): string | null {
  const exact = PAGE_TITLES[pathname];
  if (exact) return exact;
  const key = Object.keys(PAGE_TITLES).find((k) => k !== "/" && pathname.startsWith(`${k}/`));
  return key ? PAGE_TITLES[key] : null;
}

/** Phone large titles differ for a few routes (Home greets, Plan is named after the tab). */
export const PHONE_TITLES: Record<string, string> = {
  "/": "Home",
  "/budgets": "Plan",
  "/goals": "Plan",
  "/stats": "Plan",
  "/portfolio": "Invest",
};

export function phoneTitleFor(pathname: string): string | null {
  return PHONE_TITLES[pathname] ?? titleFor(pathname);
}
