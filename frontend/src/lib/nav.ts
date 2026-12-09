import {
  BarChart3,
  CircleUser,
  Home,
  Landmark,
  LayoutDashboard,
  ListChecks,
  ListTree,
  PiggyBank,
  LineChart,
  Plane,
  ReceiptText,
  Repeat,
  Scale,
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
  /** Match the listed paths themselves only, not the pages below them. */
  exact?: boolean;
}

export const DESKTOP_NAV: readonly NavItem[] = [
  { href: "/", label: "Overview", icon: LayoutDashboard, match: ["/"] },
  { href: "/transactions", label: "Activity", icon: ArrowLeftRight, match: ["/transactions"] },
  { href: "/review", label: "Review", icon: ListChecks, match: ["/review"], badge: "review" },
  { href: "/accounts", label: "Accounts", icon: Landmark, match: ["/accounts"] },
  { href: "/portfolio", label: "Portfolio", icon: TrendingUp, match: ["/portfolio"] },
  { href: "/budgets", label: "Budgets and goals", icon: PiggyBank, match: ["/budgets", "/goals"] },
  { href: "/stats", label: "Statistics", icon: BarChart3, match: ["/stats", "/categories/"] },
  { href: "/averages", label: "Averages", icon: Scale, match: ["/averages"] },
  { href: "/subscriptions", label: "Subscriptions", icon: Repeat, match: ["/subscriptions"] },
  { href: "/cashflow", label: "Cash flow", icon: LineChart, match: ["/cashflow"] },
  { href: "/bills", label: "Bills", icon: ReceiptText, match: ["/bills"] },
];

/** The phone tab bar: Home, Activity, (centre Add), Invest, Plan. Plan holds Budgets, Goals and Statistics. */
export const TAB_NAV: readonly NavItem[] = [
  { href: "/", label: "Home", icon: Home, match: ["/"] },
  { href: "/transactions", label: "Activity", icon: ArrowLeftRight, match: ["/transactions", "/review"], badge: "review" },
  { href: "/portfolio", label: "Invest", icon: TrendingUp, match: ["/portfolio"] },
  { href: "/budgets", label: "Plan", icon: PiggyBank, match: ["/budgets", "/goals", "/stats", "/averages", "/subscriptions", "/cashflow", "/bills", "/categories/"] },
];

export const SETTINGS_ITEM: NavItem = { href: "/settings", label: "Settings", icon: Settings, match: ["/settings"] };

/** Categories and Rules live under Settings. Their routes are unchanged. */
export const SETTINGS_NAV: readonly NavItem[] = [
  SETTINGS_ITEM,
  { href: "/categories", label: "Categories", icon: ListTree, match: ["/categories"], exact: true },
  { href: "/merchants", label: "Rules", icon: CircleUser, match: ["/merchants"] },
  { href: "/names", label: "Names", icon: Tags, match: ["/names"] },
  { href: "/trips", label: "Trips", icon: Plane, match: ["/trips"] },
];

/** `match` entries are path prefixes ("/stats" also matches "/stats/2026"). An entry ending in a slash
 *  matches only the pages below it ("/categories/" is a category page, not the categories list), and
 *  `exact` limits the item to the listed paths themselves. */
export function isActive(pathname: string, item: Pick<NavItem, "match" | "exact">): boolean {
  return item.match.some((m) => {
    if (m === "/") return pathname === "/";
    if (m.endsWith("/")) return pathname.startsWith(m) && pathname.length > m.length;
    return pathname === m || (!item.exact && pathname.startsWith(`${m}/`));
  });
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
  "/averages": "Averages",
  "/subscriptions": "Subscriptions",
  "/cashflow": "Cash flow",
  "/bills": "Bills",
  "/stats/merchants": "Merchants",
  "/categories/": "Category",
  "/settings": "Settings",
  "/categories": "Categories",
  "/merchants": "Merchant rules",
  "/names": "Check names",
  "/trips": "Trips",
  "/share": "Shared file",
  "/import": "Import a statement",
  "/move": "Move money",
};

export function titleFor(pathname: string): string | null {
  const exact = PAGE_TITLES[pathname];
  if (exact) return exact;
  // A category page ("/categories/<id>") is not Settings, whatever "/categories" is.
  if (pathname.startsWith("/categories/") && pathname.length > "/categories/".length) return PAGE_TITLES["/categories/"];
  const key = Object.keys(PAGE_TITLES).find((k) => k !== "/" && !k.endsWith("/") && pathname.startsWith(`${k}/`));
  return key ? PAGE_TITLES[key] : null;
}

/** Phone large titles differ for a few routes (Home greets, Plan is named after the tab). */
export const PHONE_TITLES: Record<string, string> = {
  "/": "Home",
  "/budgets": "Plan",
  "/goals": "Plan",
  "/stats": "Plan",
  "/averages": "Plan",
  "/subscriptions": "Plan",
  "/cashflow": "Plan",
  "/bills": "Plan",
  "/stats/merchants": "Plan",
  "/portfolio": "Invest",
};

export function phoneTitleFor(pathname: string): string | null {
  return PHONE_TITLES[pathname] ?? titleFor(pathname);
}
