# Finpilot design: refined glass

The final design for the new frontend. Mockups of every screen: `refined.html` next to this file
(desktop 1440 and phone 390, light and dark). This file is the spec to build from. Where the
mockups and this file disagree, this file wins.

Stack: Next.js 16, React 19, Tailwind 4, shadcn with style `base-nova` (Base UI primitives),
lucide icons, recharts. All tokens below are shadcn semantic variables, so installed components
pick them up without a parallel system. Edit only `src/app/globals.css` for tokens.

## 1. Principles

1. **Same app, finished.** Glass, the colour mesh, Geist, light and dark stay. The accent is iris
   (graphite neutrals, one accent hue); the electric cobalt is gone. Nothing is coloured for decoration.
2. **Glass is for chrome, not for text blocks.** Sidebar, tab bar, sheets, dialogs, popovers and
   toasts are glass. Content sits on calmer, more opaque cards so figures read cleanly.
3. **One loud thing per screen.** On the dashboard that is the net worth figure, on the portfolio the
   portfolio value. Everything else is quiet: one weight step, one colour step.
6. **Colour means something, or it is not there.** Hue is for data series, gain and loss, and status.
   Chips, avatars, dates and tags are neutral. The colour analysis behind this is `COLOR.md`, the
   three systems that were compared are in `colors.html`.
4. **Money is never ambiguous.** Pending, booked, transfer and estimate each have a shape, a word
   and a colour, never colour alone.
5. **Every gesture has a button.** Swipe, drag and hover actions also exist as visible controls.

## 2. Tokens (Tailwind 4, `globals.css`)

Replace the current `:root` and `.dark` blocks with these. Keep hex and rgba as written.

```css
:root {
  --background: #f1f2f6;
  --foreground: #16171e;
  --card: rgba(255,255,255,.84);
  --card-foreground: #16171e;
  --popover: rgba(255,255,255,.90);
  --popover-foreground: #16171e;
  --primary: #6050b3;
  --primary-foreground: #ffffff;
  --secondary: rgba(22,23,30,0.05);
  --secondary-foreground: #16171e;
  --muted: rgba(22,23,30,0.045);
  --muted-foreground: #595a64;
  --accent: rgba(96,80,179,0.085);
  --accent-foreground: #51429c;
  --destructive: #9e2729;
  --border: rgba(22,23,30,0.11);
  --input: rgba(22,23,30,0.18);
  --ring: #6e60c3;
  --chart-1: #807dc3;
  --chart-2: #a97e33;
  --chart-3: #06999a;
  --chart-4: #ba714f;
  --chart-5: #528ac3;
  --chart-6: #b76a89;
  --chart-muted: #a3a4ac;
  --sidebar: rgba(255,255,255,.58);
  --sidebar-foreground: #16171e;
  --sidebar-primary: #6050b3;
  --sidebar-primary-foreground: #ffffff;
  --sidebar-accent: rgba(96,80,179,0.085);
  --sidebar-accent-foreground: #51429c;
  --sidebar-border: rgba(22,23,30,0.06);
  --sidebar-ring: #6e60c3;
  --gain: #02613b;
  --loss: #9e2729;
  --warning: #78490b;
  --pending: #595a64;
  --background-2: #f9f9fb;
  --mesh-1: rgba(124,109,217,0.14);
  --mesh-2: rgba(96,167,214,0.08);
  --mesh-3: rgba(220,184,122,0.1);
  --glass: rgba(255,255,255,.58);
  --glass-strong: rgba(255,255,255,.86);
  --rim-hi: rgba(255,255,255,.95);
  --rim-lo: rgba(255,255,255,.35);
  --rim-a: rgba(255,255,255,.95);
  --rim-b: rgba(124,111,212,0.2);
  --shadow-color: rgba(31,32,48,0.16);
  --tone-ink-base: #0c0d12;
  --scrim: rgba(20,21,31,0.3);
  --radius: 0.75rem;
}

.dark {
  color-scheme: dark;
  --background: #0a0b0f;
  --foreground: #f3f3f6;
  --card: rgba(24,25,31,0.78);
  --card-foreground: #f3f3f6;
  --popover: rgba(29,30,36,0.92);
  --popover-foreground: #f3f3f6;
  --primary: #aca7f1;
  --primary-foreground: #0a0b0f;
  --secondary: rgba(255,255,255,.06);
  --secondary-foreground: #f3f3f6;
  --muted: rgba(255,255,255,.055);
  --muted-foreground: #aaacb5;
  --accent: rgba(172,167,241,0.14);
  --accent-foreground: #cac8f7;
  --destructive: #ed807e;
  --border: rgba(255,255,255,.10);
  --input: rgba(255,255,255,.14);
  --ring: #aca7f1;
  --chart-1: #8b88d3;
  --chart-2: #b7893b;
  --chart-3: #12a7a7;
  --chart-4: #ca7b57;
  --chart-5: #5b97d3;
  --chart-6: #c77596;
  --chart-muted: #62636a;
  --sidebar: rgba(34,35,43,0.46);
  --sidebar-foreground: #f3f3f6;
  --sidebar-primary: #aca7f1;
  --sidebar-primary-foreground: #0a0b0f;
  --sidebar-accent: rgba(172,167,241,0.14);
  --sidebar-accent-foreground: #cac8f7;
  --sidebar-border: rgba(255,255,255,.06);
  --sidebar-ring: #aca7f1;
  --gain: #6dd39c;
  --loss: #ed807e;
  --warning: #e5ba6f;
  --pending: #aaacb5;
  --background-2: #0f1015;
  --mesh-1: rgba(110,96,195,0.17);
  --mesh-2: rgba(49,121,166,0.08);
  --mesh-3: rgba(169,138,85,0.05);
  --glass: rgba(34,35,43,0.46);
  --glass-strong: rgba(26,27,33,0.82);
  --rim-hi: rgba(255,255,255,.12);
  --rim-lo: rgba(255,255,255,.03);
  --rim-a: rgba(255,255,255,.28);
  --rim-b: rgba(172,167,241,0.22);
  --shadow-color: rgba(0,0,0,.55);
  --tone-ink-base: #ffffff;
  --scrim: rgba(0,0,0,.5);
}
```

Register the FinPilot additions in the existing `@theme inline` block (keep the shadcn ones):

```css
@theme inline {
  --color-gain: var(--gain);
  --color-loss: var(--loss);
  --color-warning: var(--warning);
  --color-pending: var(--pending);
  --color-glass: var(--glass);
  --color-glass-strong: var(--glass-strong);
  --color-scrim: var(--scrim);
  --color-chart-6: var(--chart-6);
  --color-chart-muted: var(--chart-muted);

  --font-sans: var(--font-geist-sans);
  --font-mono: var(--font-jetbrains-mono);
  --font-heading: var(--font-geist-sans);

  /* radius scale, pinned (base-nova classes in brackets) */
  --radius-sm: 6px;    /* small accents, kbd */
  --radius-md: 10px;   /* menu, select, command items; small buttons */
  --radius-lg: 12px;   /* buttons, inputs, selects, tabs, seg control */
  --radius-xl: 20px;   /* cards, dialogs */
  --radius-2xl: 24px;  /* sidebar, side sheet, toasts, phone cards (22) */
  --radius-3xl: 34px;  /* phone bottom sheet, tab bar (32) */
  --radius-4xl: 9999px;/* badges, chips, live pill */
}

@theme {
  --shadow-xs: 0 0 #0000;
  --shadow-sm: inset 0 1px 0 var(--rim-hi);
  --shadow-md: inset 0 1px 0 var(--rim-hi), 0 14px 34px -20px var(--shadow-color);
  --shadow-lg: inset 0 1px 0 var(--rim-hi), inset 0 -1px 0 var(--rim-lo), 0 20px 44px -22px var(--shadow-color);
}
```

**Fonts.** The current `layout.tsx` loads Inter into `--font-geist-sans`. Switch to the real face:
`import { Geist, JetBrains_Mono } from "next/font/google"`, `Geist({ variable: "--font-geist-sans", subsets: ["latin"] })`,
`JetBrains_Mono({ variable: "--font-jetbrains-mono", subsets: ["latin"], weight: ["500","600"] })`.

**Dark mode** stays the `.dark` class on `<html>` (existing toggle). Set `color-scheme: dark` in
`.dark` and `<meta name="theme-color">` to `#eef0f5` / `#070810` per theme.

### Contrast on glass (checked)

Ratios are computed on the composed surface: the token's fill over the strongest mesh blob over
the background, which is the worst case.

| Theme | Surface | Text token | Ratio |
|---|---|---|---|
| light | card | `--foreground` | 17.15:1 |
| light | card | `--muted-foreground` | 6.56:1 |
| light | card | `--accent-foreground` | 7.72:1 |
| light | card | `--primary` | 6.12:1 |
| light | card | `--gain` | 7.26:1 |
| light | card | `--loss` | 7.26:1 |
| light | card | `--warning` | 7.31:1 |
| light | glass | `--foreground` | 16.02:1 |
| light | glass | `--muted-foreground` | 6.13:1 |
| light | glass | `--accent-foreground` | 7.22:1 |
| light | glass | `--primary` | 5.71:1 |
| light | glass | `--gain` | 6.78:1 |
| light | glass | `--loss` | 6.78:1 |
| light | glass | `--warning` | 6.83:1 |
| light | popover | `--foreground` | 17.41:1 |
| light | popover | `--muted-foreground` | 6.66:1 |
| light | popover | `--accent-foreground` | 7.84:1 |
| light | popover | `--primary` | 6.21:1 |
| light | popover | `--gain` | 7.37:1 |
| light | popover | `--loss` | 7.37:1 |
| light | popover | `--warning` | 7.43:1 |
| dark | card | `--foreground` | 15.75:1 |
| dark | card | `--muted-foreground` | 7.71:1 |
| dark | card | `--accent-foreground` | 10.9:1 |
| dark | card | `--primary` | 7.94:1 |
| dark | card | `--gain` | 9.51:1 |
| dark | card | `--loss` | 6.64:1 |
| dark | card | `--warning` | 9.62:1 |
| dark | glass | `--foreground` | 14.85:1 |
| dark | glass | `--muted-foreground` | 7.27:1 |
| dark | glass | `--accent-foreground` | 10.27:1 |
| dark | glass | `--primary` | 7.48:1 |
| dark | glass | `--gain` | 8.96:1 |
| dark | glass | `--loss` | 6.26:1 |
| dark | glass | `--warning` | 9.07:1 |
| dark | popover | `--foreground` | 15.05:1 |
| dark | popover | `--muted-foreground` | 7.36:1 |
| dark | popover | `--accent-foreground` | 10.41:1 |
| dark | popover | `--primary` | 7.58:1 |
| dark | popover | `--gain` | 9.08:1 |
| dark | popover | `--loss` | 6.34:1 |
| dark | popover | `--warning` | 9.19:1 |

Rule: on `glass` use only `foreground`, `muted-foreground` and `accent-foreground` for text. Active
nav and active tabs therefore use `accent-foreground`, not `primary`. Focus rings and non-text
marks need 3:1 and all pass.

## 2b. Colour: one accent, six equal data hues, neutral everything else

The full analysis (what was wrong, three candidate systems, why this one) is `COLOR.md`; the
systems side by side, with samples in both themes, are in `colors.html`. This is the chosen
system, **graphite and iris**.

**Neutrals** are graphite: hue 280 at chroma 0.004 to 0.016, so the page is not blue-tinted any more
(the old dark background was hue 277 at chroma 0.018). **The accent** is iris, `--primary`
`#6050b3` (OKLCH 0.50 0.151 287) light and `#aca7f1` dark. It is the only hue used
for interaction: primary button, focus ring, active nav, selected segment, selected row, links,
count badges, the month tile tint, the net worth and portfolio value lines, and the mesh.

**Data palette.** Six hues at one lightness and one chroma (light OKLCH L 0.62, C 0.105; dark L 0.66,
C 0.11), so no series shouts and none fades. Slot 1 is the accent hue at data strength, which ties
the charts to the brand. Built and ordered with the dataviz method and run through its validator
(`validate_palette.js`) on the composed card surface (light `#fafafd`, dark `#191922`).

| Slot | Hue | Light | Dark | Light OKLCH (L C H) | Default entities |
|---|---|---|---|---|---|
| `--chart-1` | iris | `#807dc3` | `#8b88d3` | 0.62 0.105 285 | bank, Transport, holding 1 |
| `--chart-2` | ochre | `#a97e33` | `#b7893b` | 0.62 0.106 78 | credit card, Eating out, holding 2 |
| `--chart-3` | teal | `#06999a` | `#12a7a7` | 0.62 0.105 196 | savings, Groceries, holding 3 |
| `--chart-4` | clay | `#ba714f` | `#ca7b57` | 0.62 0.104 45 | depot, Electronics, holding 4 |
| `--chart-5` | steel | `#528ac3` | `#5b97d3` | 0.62 0.105 250 | Phone and internet, holding 5 |
| `--chart-6` | rose | `#b76a89` | `#c77596` | 0.62 0.105 355 | Shopping, holding 6 |
| `--chart-muted` | grey | `#a3a4ac` | `#62636a` | 0.72 0.012 280 | Other, previous period |

Validator, adjacent pairs (bars, stacks, lines, lists): light worst CVD Delta E 9.3 (target 8),
normal vision 16.6 (floor 15), all six at least 3:1 on the card; dark CVD 9.6, normal vision 17.4,
all at least 3:1. Every check passes in both themes. Under `--pairs all` (scatter-like views) slots 1
and 3 sit in the 6 to 8 band (6.6 light, 7.2 dark): there, direct-label every series or fold to two.

**Semantic colours** are tuned to the same set, never used as a series:
gain `#02613b` / `#6dd39c`, loss `#9e2729` / `#ed807e`, warning `#78490b` /
`#e5ba6f`, pending = `muted-foreground` plus the dashed shape. Light gain and loss are dark
enough to keep 4.5:1 even straight on the mesh; dark gain is chroma 0.125 instead of the old neon 0.18.

**Entity colours are fixed, never by rank.** A colour belongs to the entity and stays when filters
change the set:

- Account types: bank `c1`, savings `c3`, credit card `c2`, depot `c4` (used in the net worth split
  bar and charts only, not on the account rows).
- Categories: stored per category (`categories.color`, one of the slot names). Defaults:
  Groceries `c3`, Eating out `c2`, Shopping `c6`, Transport `c1`, Phone and internet `c5`,
  Electronics `c4`, everything else `chart-muted`.
- Holdings: assigned in the order they were first bought, slot 1 to 6, stored on the position so
  it survives sells. Used in the allocation bar, the weight bar, the corner dot on the ticker chip and
  the holding's price line. Past 6 holdings the smallest fold into "Other" in charts.

**Where colour goes, and where it does not.**

| Carries colour | Stays neutral |
|---|---|
| Chart marks, legends, allocation and split bars | Card header chips (muted fill, muted icon) |
| 8px identity dot before a category; 10px corner dot on a holding chip | Row avatars and initials (muted fill, foreground letter) |
| Gain and loss amounts, with sign | Date chips (muted fill) |
| Status badges with word and icon (On track, Close, Over) | Review kind tags, Transfer badge, live pill (gain dot only) |
| Accent: primary actions, selection, focus, links, month tile | Trade markers (ink), account icons |
| Budget bars: accent fill, warning when Close, hatched loss end when Over | Text: never painted in a series colour |

One tinted delta pill per card (the card's main change); changes in rows and tables are plain
`gain` or `loss` text.

```css
/* chips are neutral; identity is a dot */
.tone-chip {
  display: grid; place-items: center; border-radius: 11px;          /* 9px in card headers */
  background: var(--muted); box-shadow: inset 0 0 0 1px var(--border);
  color: var(--muted-foreground);                                    /* letters: var(--foreground) */
}
[data-tone="c1"] { --tone: var(--chart-1); } /* ...c2 to c6, cm = --chart-muted */
.tone-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--tone); }
.holding-chip .tone-dot { position: absolute; right: -2px; bottom: -2px; width: 10px; height: 10px;
  box-shadow: 0 0 0 2px var(--card); }
```

## 3. Materials

```css
@layer components {
  /* chrome: sidebar, tab bar, sheets, dialogs, popovers, toasts */
  .glass {
    position: relative;
    background: var(--glass);
    -webkit-backdrop-filter: blur(30px) saturate(190%);
    backdrop-filter: blur(30px) saturate(190%);
    box-shadow: var(--shadow-lg);
  }
  .glass::after { /* 1px rim light */
    content: ""; position: absolute; inset: 0; border-radius: inherit; padding: 1px; pointer-events: none;
    background: linear-gradient(155deg, var(--rim-a), transparent 38%, transparent 64%, var(--rim-b));
    mask: linear-gradient(#000 0 0) content-box, linear-gradient(#000 0 0);
    -webkit-mask-composite: xor; mask-composite: exclude;
  }
  .glass-strong { background: var(--glass-strong); } /* sheets, dialogs, login card: text-heavy chrome */

  /* content: shadcn Card */
  .surface {
    background: var(--card);
    -webkit-backdrop-filter: blur(20px) saturate(160%);
    backdrop-filter: blur(20px) saturate(160%);
    border: 1px solid var(--border);
    box-shadow: var(--shadow-md);
  }
}

/* page background: keep the existing body::before, with these values */
body { background: linear-gradient(180deg, var(--background), var(--background-2)) fixed; }
body::before {
  content: ""; position: fixed; inset: 0; z-index: -1; pointer-events: none;
  background:
    radial-gradient(ellipse 60% 42% at 10% 6%, var(--mesh-1), transparent 62%),
    radial-gradient(ellipse 46% 36% at 92% 18%, var(--mesh-2), transparent 58%),
    radial-gradient(ellipse 52% 40% at 78% 94%, var(--mesh-3), transparent 58%);
}
@supports not (backdrop-filter: blur(1px)) { .glass { background: var(--glass-strong); } }
```

Apply them through the shadcn components, not ad hoc: `Card` gets `surface` in its base class,
`Sheet`, `Drawer`, `Dialog`, `AlertDialog`, `Popover`, `DropdownMenu`, `Tooltip` content and the
Sonner toaster get `glass glass-strong`. The `Sidebar` and the phone tab bar get `glass`.
Performance: at most 3 backdrop-filter layers stacked in one viewport (mesh, chrome, one overlay);
list rows and table cells never get blur.

| Layer | Material | Radius | Elevation |
|---|---|---|---|
| Page | mesh on `background` | none | none |
| Sidebar (desktop), tab bar (phone) | glass | 24 / 32 | shadow-lg |
| Card, widget | surface (`card`) | 20 (phone 22) | shadow-md |
| Row group inside a page (phone lists) | surface, flat | 18 | shadow-sm |
| Pending group | transparent, 1.5px dashed `foreground/18%` | 18 | none |
| Side sheet, dialog | glass-strong | 24 | shadow-lg + scrim |
| Bottom sheet | glass-strong, inset 8px | 34 top, 40 bottom | shadow-lg + scrim |
| Controls (button, input, seg) | `card` or `primary` | 12 | none (primary: 0 8px 18px -10px primary) |
| Badge, chip, pill | tint | full | none |

Scrim: `var(--scrim)` (light 28% navy, dark 50% black). Nested radius rule: inner = outer minus
padding (card 20, inner tile 14 to 16).

## 4. Typography

Geist for everything, tabular figures for every number (`font-variant-numeric: tabular-nums`, set
once on `body` via the `tabular-nums` utility on `html`). JetBrains Mono only for tickers, agent
key fragments and code; amounts are Geist. Minimum text 12px; 11px only for tab bar labels.
Body line height 1.45; headings `text-wrap: balance`; prose `text-wrap: pretty`.

Use `type-*` utilities (not `text-*` keys, which `cn()` would treat as colours):

| Utility | Size / weight / tracking / line | Use |
|---|---|---|
| `type-figure-hero` | 52px / 620 / -0.035em / 1.04 (phone 42px) | net worth, portfolio value |
| `type-figure-lg` | 34px / 620 / -0.03em / 1.1 | detail amounts, plan totals |
| `type-figure` | 22px / 620 / -0.02em / 1.2 | card figures, month tile |
| `type-figure-sm` | 18px / 620 / -0.015em | small tiles |
| `type-large-title` | 34px / 700 / -0.03em / 1.1 | phone screen titles |
| `type-title` | 28px / 650 / -0.025em / 1.15 | desktop page titles (h1) |
| `type-card-title` | 15px / 620 / -0.01em | CardTitle, section heads (h2) |
| `type-body` | 14px / 400 / 0 / 1.45 | body, row titles at 580 |
| `type-meta` | 12.5px / 500 | row meta, labels (muted-foreground) |
| `type-caption` | 12px / 500 | legends, help text |

```css
@utility type-figure-hero { font-size: 52px; font-weight: 620; letter-spacing: -0.035em; line-height: 1.04; font-variant-numeric: tabular-nums; }
/* ...one @utility per row above, same pattern */
```

**Currency label.** In figures, `CHF` is a separate span: 0.5em of the figure size, weight 560,
`muted-foreground`, raised 0.32em, 0.28em gap. In rows and tables the currency is omitted (the
column or card says CHF once). In prose, `CHF` and the number are joined with a non-breaking space.

## 4b. Hierarchy rules

Three levels on every card, and they must be visibly different:

1. **Figure** (the number the card exists for): `type-figure*`, `foreground`, weight 620.
2. **Row content**: title 14px / 600 `foreground`, amount 14.5px / 640 tabular, right-aligned.
3. **Meta**: 12.5 to 13px / 500 `muted-foreground`, never smaller than 12px, never lighter than
   `muted-foreground`.

Each widget type has its own treatment so the dashboard does not read as identical boxes, through
shape and hierarchy rather than hue: the net worth card carries the hero figure and the accent area
line; the month tile is tinted (`primary` 14% to `card`, border `primary` 24%); accounts use neutral
icon chips; budgets use accent bars with a category dot and a status badge; upcoming uses neutral
date chips (day over month); portfolio shows the allocation bar in holding colours; recent uses
neutral initials with a category dot. Card headers: 30px neutral chip, title 16px / 650, 16px gap below. Group headers in lists
(dates, Pending) are 13px / 650 `foreground`, the group total in `muted-foreground`. Change values
are pills (`delta`): `gain` or `loss` text on a 12% tint of the same colour, with an arrow icon.
Card padding 22px on desktop, 16px on the phone; rows are at least 52px high.

## 5. Spacing, layout, breakpoints

4px base; use 4, 8, 12, 16, 20, 24, 32, 48. Gaps with `gap-*`, never `space-*`.

| Breakpoint | Width | Layout |
|---|---|---|
| phone | < 768px | single column, 18px side gutter + safe area, large title, floating tab bar |
| tablet | 768 to 1023 | sidebar collapses to the 76px icon rail, 8-column grid |
| desktop | >= 1024 | floating sidebar 236px (inset 14px), 12-column grid, gap 16, main padding 24/36 |
| wide | >= 1600 | content max-width 1320px, centred in the main area |

Dashboard desktop grid: net worth `col-span-8`, month tile `col-span-4`; accounts, budgets,
upcoming `col-span-4` each; portfolio and recent `col-span-6`. Widgets remain user-editable (order
and span 4/6/8/12); Edit layout must offer Move up, Move down and Size buttons as well as drag.

Phone: content padding `54px 18px calc(112px + env(safe-area-inset-bottom))` so nothing hides
behind the tab bar. Tab bar: `left/right 16px`, `bottom: calc(22px + env(safe-area-inset-bottom))`,
height 64, radius 32. Touch targets 44px minimum (icon buttons 44, tabs 56, centre add 52 plus
padding to 56).

## 6. Navigation

Desktop sidebar (shadcn `Sidebar`, floating variant): Overview, Activity, Review (count badge),
Accounts, Portfolio, Budgets and goals, Statistics. Footer: avatar, name, Settings link. Categories
and Rules move into Settings. Active item: `sidebar-accent` fill, `sidebar-accent-foreground`
text, `aria-current="page"`.

Phone tab bar: Home, Activity (review count badge), centre Add, Invest, Plan. Plan holds Budgets,
Goals and Statistics in a segmented control (`ToggleGroup`). Accounts open from the Home account
list; Settings from the avatar on Home. The Add button opens the Add or import `Drawer`.

URL state: filters, search, month, selected account, open transaction (`?tx=`), Plan segment and
chart range live in query params (nuqs or `useSearchParams`). Back closes sheets.

## 7. Components (shadcn mapping)

Install with the CLI in the frontend folder: `card sheet drawer dialog alert-dialog popover
dropdown-menu select combobox command input input-group textarea field input-otp toggle-group
tabs table badge separator skeleton empty alert sonner tooltip chart scroll-area switch avatar
progress spinner sidebar`.

| Pattern | shadcn component | Notes |
|---|---|---|
| Widget, panel | `Card` + `CardHeader/CardTitle/CardAction/CardContent` | icon 16px `muted-foreground` before the title |
| Month tile | `Card` with tint `bg-[linear-gradient(140deg,color-mix(in_srgb,var(--primary)_9%,var(--card)),var(--card))]` | 3 figures + pace bar |
| Transaction row | custom `TransactionRow` (button) | 52px min height, avatar 36, title 14/580, meta 12.5 muted, amount right |
| Row group | `Card` flat, `padding 2px 16px` | dividers are `Separator` |
| Transaction detail | `Sheet side="right"` (desktop), `Drawer` (phone) | width 440, title in `SheetTitle` |
| Split | nested `Drawer` / second `Sheet` view | Save disabled until parts equal the amount |
| Add or import | `Dialog` (desktop), `Drawer` (phone) | three option rows + drop zone |
| Import result | `Dialog` / full-screen route on phone | counts, balance check, review list |
| Review item | `Card` flat + `Button`s | first button `default`, Dismiss `ghost` |
| Filters | `ToggleGroup` chips + `Popover`/`Select` for account and month | counts inside chips |
| Search | `InputGroup` + `InputGroupInput` | placeholder ends with … |
| Category picker | `Combobox` | shows the rule that set it |
| Status | `Badge` variants: `ok`, `warn`, `bad`, `pending` (dashed), `transfer` | add these cva variants |
| Live pill | `Badge` variant `live` with `role="status"` | neutral pill, `gain` dot; grey dot in the `stale` variant with time |
| Segmented control | `ToggleGroup type="single"` | active: card fill, accent-foreground text |
| Portfolio page | `Card` bento on the 12-column grid | value card `col-span-7`; selected holding card `col-span-5 row-span-2`; holdings table `col-span-7`. Phone: value card, holdings list, selected holding card in the flow |
| Holdings | `Table` (desktop), row list (phone) | columns Holding, Weight (bar in holding colour plus %), Value, Today, Total return. Rows are buttons with `aria-selected`; selected row: `primary` 9% over `card`, 3px `primary` inset bar on the left. Selecting sets `?holding=VWRL` (VWRL by default) |
| Selected holding card | `Card` with `aria-live="polite"` | ticker chip with corner dot, name, exchange, Details link; price `type-figure-lg` and today change; `ToggleGroup` 1D 1W 1M 1Y All; price chart in the holding colour with buy and dividend markers and average cost; three figures in one row: Position value (units), Cost (avg), Profit and loss (%); latest 2 trades; Sell and Buy more (both outline, Add trade in the header is the one primary) |
| Holding full detail | `Drawer` full height (phone only) | opened by Details: stats grid, all trades, Sell and Buy more. Desktop needs no sheet, the card is the detail |
| Statements reconcile | `Table` + status `Badge` + `Button size="sm"` | |
| TOTP | `InputOTP` 2 groups of 3 | `autocomplete="one-time-code"` |
| Loading | `Skeleton` | in the real layout |
| Empty | `Empty` | one primary action |
| Error | `Alert variant="destructive"` | next to the affected data |
| Toast | Sonner `toast()` (Base UI project uses the `toast` component per shadcn rules) | Undo for deletes |
| Confirm | `AlertDialog` | revoke key, sign out everywhere, delete, turn off two-step |

Button variants (keep base-nova names, change sizes): default height 36 (desktop) / 44 (phone),
`sm` 32, `lg` 48; radius 12 (`rounded-lg`); primary gets `shadow-[inset_0_1px_0_rgb(255_255_255/.28),0_8px_18px_-10px_var(--primary)]`.
`destructive` stays the tinted shadcn version. Inputs 40 / 46 on phone, 16px font on phone (no iOS zoom).

## 8. Money, dates and conventions

Formatting, always through `Intl`, never hand-built:

```ts
const nf = new Intl.NumberFormat("de-CH", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
export const amount = (v: number) => nf.format(v).replace("-", "−");          // 1'234.50, −64.35
export const signed = (v: number) => (v > 0 ? "+" : "") + amount(v);              // +45.00
export const pct = new Intl.NumberFormat("de-CH", { style: "percent", minimumFractionDigits: 2, signDisplay: "exceptZero" });
export const dayMonth = new Intl.DateTimeFormat("de-CH", { day: "2-digit", month: "2-digit", timeZone: "Europe/Zurich" }); // 12.11.
export const fullDate = new Intl.DateTimeFormat("de-CH", { dateStyle: "medium", timeZone: "Europe/Zurich" });              // 12.11.2026
export const longDay = new Intl.DateTimeFormat("en-CH", { weekday: "long", day: "numeric", month: "long", timeZone: "Europe/Zurich" }); // Thursday, 12 November
```

- Group separator is whatever `de-CH` returns (an apostrophe); minus is U+2212; plus shown only
  for money in. Outgoing amounts in lists are shown with the minus, in `foreground`.
- Dates: `12.11.` within the current year, `12.11.2025` otherwise, `Today` / `Yesterday` for the
  last two days in lists. Times 24h `12:41`.
- Render dates on the client or pass the server's formatted string, so hydration matches.
- Percent changes: `+1.47%`; colour `gain` / `loss` plus an up or down arrow icon.

States of a transaction:

| State | Avatar | Amount | Badge | Counts toward |
|---|---|---|---|---|
| Booked | tinted square, initial | `foreground` 620 | none | the month it happened |
| Pending | dashed 1.5px outline | `pending` 560, dotted underline (offset 4px) | dashed `Pending` + clock | the month it happened |
| Money in | `gain` tint | `gain`, leading + | none | income |
| Transfer (card bill, savings, own accounts) | `accent` tint, repeat icon | `muted-foreground` 560 | `Transfer` | nothing |
| In review | not in lists until decided | | `To review` count | nothing |

Card bill rule: card purchases count on the day they are made. The bill paid from Valiant is a
transfer and never spending. The card page shows spent this cycle and bill owed side by side and
never adds them. Safe to spend = spending plan minus spent (incl. pending) minus fixed items still
due before payday.

## 9. Charts (recharts through shadcn `Chart`)

```ts
export const chartConfig = {
  networth:  { label: "Net worth",  color: "var(--chart-1)" },
  bank:      { label: "Bank",       color: "var(--chart-1)" },
  savings:   { label: "Savings",    color: "var(--chart-3)" },
  card:      { label: "Card",       color: "var(--chart-2)" },
  depot:     { label: "Depot",      color: "var(--chart-4)" },
  previous:  { label: "Last month", color: "var(--chart-muted)" },
  // categories and holdings: build the config from each entity's stored slot, e.g.
  // { [category.id]: { label: category.name, color: `var(--chart-${category.slot})` } }
};
```

- **Lines and areas:** `strokeWidth={2.25}`, `type="monotone"`, `dot={false}`, `activeDot={{ r: 4.5, strokeWidth: 2.5, stroke: "var(--card)" }}`;
  area fill is a vertical gradient from the series colour at 24% to 0%; the last point always shows a dot.
- **Grid:** `<CartesianGrid vertical={false} strokeDasharray="3 4" stroke="var(--border)" />`.
  3 to 4 horizontal lines with round values (70'000, 75'000).
- **Axes:** `tickLine={false} axisLine={false}`, ticks 11px `muted-foreground`, y ticks formatted
  without decimals (`75'000`), x as `Nov` or `12.11.`.
- **Tooltip:** `ChartTooltipContent` styled as glass-strong, radius 12, padding 8/10, shows the
  period, the amount in `type-body` 600 with `CHF`, and the change vs the previous point in `gain`/`loss`.
  Cursor: dashed vertical line `foreground` at 25%.
- **Text in charts** wears text tokens (`muted-foreground` ticks, `foreground` direct labels), never a
  series colour.
- **Bars:** radius 5 (columns) or 7 (horizontal); horizontal category bars sorted descending with
  the value printed at the right; previous period as a 2px tick, not a second bar.
- **Running period** (current month) is hatched: pattern of the series colour at 35% with solid
  2.5px stripes at 45 degrees, and a caption says why.
- **Part of whole:** stacked bar (10 to 14px, 2px gaps) in entity colours with a labelled list; no donuts.
- **Area fill:** vertical gradient, series colour at 38% at the top, 10% at 65%, 0 at the base.
- **Portfolio value:** one area line in `primary` (gradient 22% to 0), y not from zero, 3 gridlines
  (40'000, 45'000, 50'000). Not stacked: composition is the allocation bar and the weight column.
- **Net worth:** area line in `primary`, same spec.
- **Spending per month:** columns stacked by category in category colours with 2px gaps; the
  running month at 55% opacity with a caption. Legend lists the categories.
- **Spending by category:** each bar in its category colour, previous month as a 2px
  `foreground` tick, change vs last month under the amount in `loss` (more) or `gain` (less).
- **Holding price chart:** line and gradient in the holding colour; average cost as a dashed
  `foreground` reference line labelled "Your average 108.33" at the right end, under the line; trade
  markers in ink, never in status colours (buying is not a gain): buys as 17px `foreground` circles
  with an up chevron in `card`, sells as `foreground`-outlined circles with a down chevron, dividends
  as 16px `card` squares with a 1.5px `foreground` ring and "D". Markers have a 2.5px `card` ring and
  their own legend. Tooltip on a marker shows the trade (date, units, price, amount).
- **Accessibility:** every chart has `role="img"` and an `aria-label` summary, plus a Show as
  table toggle rendering a shadcn `Table` of the same data. Series differ by line style (solid vs
  dashed) as well as colour. Animations: recharts `isAnimationActive` off under reduced motion.

## 10. Motion

| Token | Duration | Easing | Use |
|---|---|---|---|
| `--ease-out` | | `cubic-bezier(0.22, 1, 0.36, 1)` | entrances, sheets |
| `--ease-in-out` | | `cubic-bezier(0.65, 0, 0.35, 1)` | layout, segmented thumb |
| fast | 120ms | ease-out | hover, press (`scale(.97)`), focus ring |
| base | 200ms | ease-out | badges, chips, toggles, tooltip |
| sheet in | 320ms | ease-out | Sheet, Drawer, Dialog (opacity + translate) |
| sheet out | 200ms | ease-in | exits are faster than entrances |
| page | 360ms | ease-out | first load only: cards fade up 8px, 40ms stagger, max 6 |
| number | 600ms | ease-out | net worth counts to a new value; flash `gain`/`loss` text colour 1.2s |

Animate only `transform` and `opacity` (and `background-color`/`color` on hover). Never
`transition: all`. Under `prefers-reduced-motion: reduce`: no stagger, no count-up, sheets fade
only, skeleton shimmer off, live pill dot does not pulse. Swipe rows follow the finger and snap
with 200ms ease-out; releasing past 40% of the action width commits.

## 11. Interaction details

- **Swipe** (phone rows): left reveals Category (`primary`, `primary-foreground` label) and Split
  (`foreground`, `background` label), 80px each. The same actions are in the detail sheet; desktop shows them on row hover
  and focus, plus a More menu. Rows are buttons, Enter opens detail.
- **Review**: keyboard A accept/match, D dismiss, J next, K previous. After a decision the item
  collapses (200ms) and a toast offers Undo for 6s.
- **Destructive**: Delete transaction gives Undo in a toast; Revoke key, Sign out everywhere,
  Turn off two-step and Delete account use `AlertDialog`.
- **Forms**: labels always visible, errors under the field in `destructive`, focus the first
  error on submit, submit stays enabled until the request starts, then shows `Spinner` and
  "Saving…". Amount inputs use `inputmode="decimal"` and accept `12.50` and `12,50`.
- **Focus**: `outline: 2px solid var(--ring); outline-offset: 2px` on actions; fields use the
  shadcn ring at `ring/25` 3px. Sticky bars must not cover the focused element (`scroll-padding`).
- **Touch**: `touch-action: manipulation` on controls, tap highlight off, `overscroll-behavior:
  contain` on sheets and drawers.

## 12. States

- **Loading:** `Skeleton` blocks in the final layout, shown only after 300ms; status text
  "Loading…" for screen readers.
- **Empty:** `Empty` with an icon tile, one sentence that says what to do, one primary action
  (Import a statement) and one ghost action.
- **Error:** `Alert variant="destructive"` next to the data it affects, saying what failed, what
  is shown instead (for example prices from 13:02) and a Try again button. Last good values stay.
- **Stale prices:** the live pill is neutral with a `gain` dot while fresh; stale, the dot goes grey
  and the pill reads `Prices from 13:02`.
- **Offline (PWA):** solid `foreground` on `background` bar under the status bar: "Offline.
  Showing data from 14:32." Changes made offline go into a visible "Waiting to sync" list with a
  count; they sync automatically when online and a toast confirms.

## 12b. Measured contrast of buttons and badges

Measured in the browser on `refined.html` after the colour round, from computed colours: each label
over every background layer up to its screen, composed over the theme background plus the strongest
mesh blob (worst case). Lowest instance per element. Every label is at least 4.5:1.

| Element | Light | Dark |
|---|---|---|
| Primary button, count badge, centre add | 6.37:1 | 8.95:1 |
| Outline button | 17.14:1 | 14.94:1 |
| Ghost button | 5.22:1 | 7.36:1 |
| Destructive button | 4.78:1 | 5.21:1 |
| Chip, selected | 6.37:1 | 8.95:1 |
| Chip, unselected | 6.56:1 | 7.67:1 |
| Segmented control, selected | 7.63:1 | 10.46:1 |
| Segmented control, unselected | 4.80:1 | 6.31:1 |
| Tab bar, active | 7.21:1 | 10.26:1 |
| Tab bar, inactive | 6.12:1 | 7.26:1 |
| Badge On track, Balanced | 4.79:1 | 7.22:1 |
| Badge Close, Gap | 4.74:1 | 7.08:1 |
| Badge Over | 4.78:1 | 5.38:1 |
| Badge Pending | 5.22:1 | 7.36:1 |
| Badge Transfer, neutral | 4.80:1 | 6.52:1 |
| Badge accent (to review) | 5.50:1 | 8.17:1 |
| Live pill | 4.80:1 | 6.31:1 |
| Change pill | 6.00:1 | 7.39:1 |
| Review kind tag | 6.02:1 | 6.62:1 |
| Neutral chip icon | 4.80:1 | 4.96:1 |
| Chip letters (row avatars) | 12.54:1 | 10.14:1 |
| Chart axis labels | 6.56:1 | 7.36:1 |
| Swipe action Category | 6.37:1 | 8.95:1 |
| Swipe action Split | 15.97:1 | 15.97:1 |
| Text link | 7.72:1 | 10.84:1 |

The lowest light values are labels that sit straight on the mesh with no card behind them (the
system specimen, Sign out on the phone settings page); on cards the same badges measure 5.9:1 or more.

Root cause of the unreadable light buttons in the previous version: a reset rule
`.scr button { color: inherit }` (specificity 0,1,1) beat `.btn-primary { color: ... }` (0,1,0), so
primary buttons drew `foreground` (dark navy) on blue. In the app: never put a `color` reset on
`button` above the component layer; shadcn's base layer is fine, a custom global rule is not.
Keep resets inside `:where()` so they carry zero specificity.

## 13. Accessibility targets

- WCAG 2.2 AA. Text 4.5:1 on its composed surface (table above), large text and non-text 3:1.
- Status never by colour alone (badges carry words; pending has a dashed shape).
- Every icon-only button has `aria-label`; decorative icons `aria-hidden`.
- Dialog, Sheet and Drawer always have a title (`sr-only` if hidden).
- Live regions: live pill and offline bar `role="status"`; errors `role="alert"`; toasts polite.
- Skip link to main content; headings in order; `aria-current="page"` on active nav.
- Brand, bank and merchant names get `translate="no"`.
- Respect `prefers-reduced-motion` and 200% zoom without horizontal scroll.

## 14. Copy

Sentence case everywhere, plain verbs, no exclamation marks, no em dashes. Buttons say what
happens: "Save changes", "Import statement", "Review 2 items", "Find the gap". Errors say what
failed and what to do. Numbers as numerals ("4 to review").

## 15. Known gaps

- The month tile needs a payday setting and a spending plan per user (new settings fields).
- Safe to spend needs upcoming fixed items before payday from recurring expenses.
- Statement reconcile needs the statement total stored per card statement import.
- Desktop Edit layout: keep the current editor, restyled; the mockups show the default layout.
