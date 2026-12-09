# Finpilot design: cobalt glass

The spec for the frontend. The November 2026 build ("refined glass, graphite and iris") keeps its
structure, type and restraint; the December 2026 revision replaces its colour world with **cobalt
glass**: a cobalt accent, coloured kind chips, a flat page and green or red value lines. `refined.html`
still shows the layouts (in the old iris colours). This file is the spec to build from; where the
mockups and this file disagree, this file wins.

Stack: Next.js 16, React 19, Tailwind 4, shadcn with style `base-nova` (Base UI primitives),
lucide icons, recharts. All tokens below are shadcn semantic variables, so installed components
pick them up without a parallel system. Edit only `src/app/globals.css` for tokens.

## 1. Principles

1. **Same app, more alive.** Real glass, Geist, light and dark. The accent is cobalt (`#2f5bff`
   light, `#7a95ff` dark, on a deep navy page). Behind the glass sits a low-contrast field of the kind
   colours that drifts slowly; cards are translucent with a light top edge, so the surfaces have depth
   without loud blobs. Motion is calm and short (150 to 300 ms, ease-out, no bounce).
2. **Glass is for chrome, not for text blocks.** Sidebar, tab bar, sheets, dialogs, popovers and
   toasts are glass. Content sits on calmer, more opaque cards so figures read cleanly.
3. **One loud thing per screen.** On the dashboard that is the net worth figure, on the portfolio the
   portfolio value. Everything else is quiet: one weight step, one colour step.
6. **Colour means something, or it is not there.** Hue is for data series, gain and loss, status, and
   the *kind* of a card (net worth green, investments orange, cards red, banks cobalt, budgets amber,
   bills teal) on its icon chip. Avatars, dates and tags stay neutral. Value lines are green when the
   shown range ends higher and red when it ends lower. Background in `COLOR.md`.
4. **Money is never ambiguous.** Pending, booked, transfer and estimate each have a shape, a word
   and a colour, never colour alone.
5. **Every gesture has a button.** Swipe, drag and hover actions also exist as visible controls.

## 2. Tokens (Tailwind 4, `globals.css`)

The `:root` and `.dark` blocks as built (`src/app/globals.css` is the source of truth):

```css
:root {
  --background: #eef0f5;
  --foreground: #12151f;
  --card: rgba(255,255,255,.9);
  --card-foreground: #12151f;
  --popover: rgba(255,255,255,.95);
  --popover-foreground: #12151f;
  --primary: #2f5bff;
  --primary-foreground: #ffffff;
  --secondary: rgba(18,21,31,0.05);
  --secondary-foreground: #12151f;
  --muted: rgba(18,21,31,0.045);
  --muted-foreground: #565b6a;
  --accent: rgba(47,91,255,0.09);
  --accent-foreground: #2146d9;
  --destructive: #c62a36;
  --border: rgba(18,21,31,0.10);
  --input: rgba(18,21,31,0.17);
  --ring: #2f5bff;
  /* Categorical data hues, validated (dataviz validate_palette, light on #ffffff). */
  --chart-1: #3a5ef0;
  --chart-2: #e08a1e;
  --chart-3: #0f9e8e;
  --chart-4: #e2574c;
  --chart-5: #8b5cd6;
  --chart-6: #c94f8a;
  --chart-muted: #a2a7b4;
  --sidebar: rgba(255,255,255,.66);
  --sidebar-foreground: #12151f;
  --sidebar-primary: #2f5bff;
  --sidebar-primary-foreground: #ffffff;
  --sidebar-accent: rgba(47,91,255,0.09);
  --sidebar-accent-foreground: #2146d9;
  --sidebar-border: rgba(18,21,31,0.06);
  --sidebar-ring: #2f5bff;
  --gain: #0b7d44;
  --loss: #c62a36;
  --warning: #8a5300;
  --pending: #565b6a;
  /* Kind colours: what a card is about (net worth, investments, cards, banks, budgets, bills). */
  --kind-worth: #0f8f4c;
  --kind-invest: #d9650a;
  --kind-card: #d8323e;
  --kind-bank: #2f5bff;
  --kind-budget: #b07208;
  --kind-bills: #0b8f81;
  --kind-neutral: #565b6a;
  --switch-knob: #ffffff;
  /* Raised control fill: the selected segment, a switch track that is off. */
  --control: #ffffff;
  --control-track: rgba(18,21,31,0.14);
  --background-2: #eef0f5;
  --glass: rgba(255,255,255,.66);
  --glass-strong: rgba(255,255,255,.94);
  --rim-hi: rgba(255,255,255,.95);
  --rim-lo: rgba(255,255,255,.35);
  --rim-a: rgba(255,255,255,.95);
  --rim-b: rgba(47,91,255,0.16);
  --shadow-color: rgba(24,32,64,0.16);
  --tone-ink-base: #0c0d12;
  --scrim: rgba(12,16,30,0.32);
  --radius: 0.75rem;
}

.dark {
  color-scheme: dark;
  --background: #070810;
  --foreground: #eef0f8;
  --card: rgba(18,21,34,0.86);
  --card-foreground: #eef0f8;
  --popover: rgba(22,26,40,0.97);
  --popover-foreground: #eef0f8;
  --primary: #7a95ff;
  --primary-foreground: #070810;
  --secondary: rgba(255,255,255,.06);
  --secondary-foreground: #eef0f8;
  --muted: rgba(255,255,255,.055);
  --muted-foreground: #a3a9bd;
  --accent: rgba(122,149,255,0.15);
  --accent-foreground: #b9c7ff;
  --destructive: #ff7b7f;
  --border: rgba(255,255,255,.09);
  --input: rgba(255,255,255,.15);
  --ring: #7a95ff;
  /* Categorical data hues, validated (dark on #141826). */
  --chart-1: #6f8cff;
  --chart-2: #c98228;
  --chart-3: #17a893;
  --chart-4: #e2625a;
  --chart-5: #9b7cf0;
  --chart-6: #d65c9c;
  --chart-muted: #5d6275;
  --sidebar: rgba(20,24,38,0.62);
  --sidebar-foreground: #eef0f8;
  --sidebar-primary: #7a95ff;
  --sidebar-primary-foreground: #070810;
  --sidebar-accent: rgba(122,149,255,0.15);
  --sidebar-accent-foreground: #b9c7ff;
  --sidebar-border: rgba(255,255,255,.06);
  --sidebar-ring: #7a95ff;
  --gain: #4ad491;
  --loss: #ff7b7f;
  --warning: #f0b44c;
  --pending: #a3a9bd;
  --kind-worth: #4ad491;
  --kind-invest: #ff9f4a;
  --kind-card: #ff7b7f;
  --kind-bank: #7a95ff;
  --kind-budget: #f0b44c;
  --kind-bills: #2cc2ad;
  --kind-neutral: #a3a9bd;
  --switch-knob: #eef0f8;
  --control: #2a3046;
  --control-track: rgba(255,255,255,0.16);
  --background-2: #070810;
  --glass: rgba(20,24,38,0.62);
  --glass-strong: rgba(20,24,38,0.94);
  --rim-hi: rgba(255,255,255,.09);
  --rim-lo: rgba(255,255,255,.03);
  --rim-a: rgba(255,255,255,.22);
  --rim-b: rgba(122,149,255,0.22);
  --shadow-color: rgba(0,0,0,.6);
  --tone-ink-base: #ffffff;
  --scrim: rgba(0,0,0,.55);
}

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

Ratios are computed on the composed surface: the token's fill over the flat page background.

| Theme | Surface | foreground | muted-fg | accent-fg | primary | gain | loss | warning |
|---|---|---|---|---|---|---|---|---|
| light | card | 17.98 | 6.69 | 7.05 | 5.10 | 5.14 | 5.48 | 6.25 |
| light | glass | 17.43 | 6.48 | 6.83 | 4.95 | 4.99 | 5.31 | 6.06 |
| light | popover | 18.10 | 6.73 | 7.09 | 5.14 | 5.18 | 5.51 | 6.29 |
| dark | card | 16.22 | 7.88 | 11.14 | 6.66 | 9.77 | 7.38 | 9.97 |
| dark | glass | 16.41 | 7.97 | 11.27 | 6.73 | 9.88 | 7.46 | 10.08 |
| dark | popover | 15.31 | 7.44 | 10.51 | 6.28 | 9.22 | 6.96 | 9.40 |

Buttons: white on `#2f5bff` 5.17:1, navy `#070810` on `#7a95ff` 7.2:1. Kind icons on their 13% tint
(non-text, 3:1 needed): light 3.1 (invest) to 4.3 (bank), dark 5.4 to 7.7.

Rule: on `glass` use only `foreground`, `muted-foreground` and `accent-foreground` for text. Active
nav and active tabs therefore use `accent-foreground`, not `primary`. Focus rings and non-text
marks need 3:1 and all pass.

## 2b. Colour: cobalt accent, kind chips, six data hues

Feedback on the November iris world was that it felt flat and violet. This revision brings back the July
colour world (cobalt, coloured type tiles, deep navy dark mode) inside the November structure.

**Neutrals** are cool grey on `#eef0f5` (light) and deep navy `#070810` (dark); cards are white glass
at 90% (light) and navy `rgba(18,21,34,.86)` (dark). **The accent** is cobalt, `--primary` `#2f5bff`
light and `#7a95ff` dark. It is the only hue used for interaction: primary button, focus ring, active
nav, links, count badges, text selection and the caret.

**Kind colours** (`--kind-*`) say what a card or account is about. They appear only on the 30px
card header chip and the account row chip (`.tone-chip[data-kind]`: 13% tint, 20% inner ring, icon
in the kind colour), never on text or data marks.

| Kind | Light | Dark | Used for |
|---|---|---|---|
| `worth` | `#0f8f4c` | `#4ad491` | Net worth, savings and pensions |
| `invest` | `#d9650a` | `#ff9f4a` | Portfolio, holdings, trades, watchlist, depots |
| `card` | `#d8323e` | `#ff7b7f` | Credit cards |
| `bank` | `#2f5bff` | `#7a95ff` | Banks, accounts, spending, the month tile |
| `budget` | `#b07208` | `#f0b44c` | Budgets and the plan |
| `bills` | `#0b8f81` | `#2cc2ad` | Upcoming payments |

**Data palette.** Six hues, run through the dataviz validator (`validate_palette.js`) against the
card (light `#ffffff`, dark `#141826`); every check passes in both themes, adjacent CVD Delta E at
least 9.1, normal vision at least 16. Amber sits under 3:1 on white, so amber series always carry a
label or the table view.

| Slot | Hue | Light | Dark |
|---|---|---|---|
| `--chart-1` | cobalt | `#3a5ef0` | `#6f8cff` |
| `--chart-2` | amber | `#e08a1e` | `#c98228` |
| `--chart-3` | teal | `#0f9e8e` | `#17a893` |
| `--chart-4` | coral | `#e2574c` | `#e2625a` |
| `--chart-5` | violet | `#8b5cd6` | `#9b7cf0` |
| `--chart-6` | rose | `#c94f8a` | `#d65c9c` |
| `--chart-muted` | grey | `#a2a7b4` | `#5d6275` |

**Semantic colours**, never a series: gain `#0b7d44` / `#4ad491`, loss `#c62a36` / `#ff7b7f`,
warning `#8a5300` / `#f0b44c`, pending = `muted-foreground` plus the dashed shape. Gains and losses
are plainly green and red.

**Value lines** (net worth, portfolio value) use `trendStroke(rangeTrend(values))`: `gain` when the
shown range ends above its start, `loss` when below, `primary` when flat. The area gradient and the
last-point dot follow the line.

**Entity colours are fixed, never by rank.** Categories carry their stored slot, holdings theirs
(first bought order). A filter never repaints the survivors.

**Controls in dark mode.** Raised controls use `--control` (`#ffffff` / `#2a3046`): the selected
segment of every segmented control. A switch's off track is `--control-track`, its knob
`--switch-knob` (white / `#eef0f8`), so no control reads as an empty black pill.

```css
.tone-chip[data-kind] {
  --k: var(--kind-neutral);
  background: color-mix(in srgb, var(--k) 13%, transparent);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--k) 20%, transparent);
  color: var(--k);
}
.tone-chip[data-kind="worth"] { --k: var(--kind-worth); } /* invest, card, bank, budget, bills */
.tone-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--tone); }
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

/* page background: the base colour under one fixed field of the kind colours (body::before:
   four soft radial tints at --field-strength, 18% light and 30% dark), drifting over 60 s on
   screens from 768px, still on phones and under reduced motion */
body { background-color: var(--background); }
@supports not (backdrop-filter: blur(1px)) { .glass { background: var(--glass-strong); } }
```

Apply them through the shadcn components, not ad hoc: `Card` gets `surface` in its base class,
`Sheet`, `Drawer`, `Dialog`, `AlertDialog`, `Popover`, `DropdownMenu`, `Tooltip` content and the
Sonner toaster get `glass glass-strong`. The `Sidebar` and the phone tab bar get `glass`.
Depth, back to front: field, cards (card at 64% light / 58% dark, blur 20, 14 on phones, an inset
top highlight `--sheen` and a 12% wash of the card's kind colour in its top-left corner), chrome
(sidebar and tab bar, 50% / 46%, blur 32), overlays (glass-strong, 94%, blur 40). Worst-case text
contrast on a tinted card: light foreground 13.5, muted 5.0; dark foreground 9.9, muted 4.8.
Performance: at most 3 backdrop-filter layers stacked in one viewport (cards, chrome, one overlay);
list rows and table cells never get blur.

| Layer | Material | Radius | Elevation |
|---|---|---|---|
| Page | `background` plus the kind-colour field (no blur) | none | none |
| Sidebar (desktop), tab bar (phone) | glass | 24 / 32 | shadow-lg |
| Card, widget | surface (`card`) | 20 (phone 22) | shadow-md |
| Row group inside a page (phone lists) | surface, flat | 18 | shadow-sm |
| Pending group | transparent, 1.5px dashed `foreground/18%` | 18 | none |
| Side sheet, dialog | glass-strong | 24 | shadow-lg + scrim |
| Bottom sheet | glass-strong, inset 8px | 34 top, 40 bottom | shadow-lg + scrim |
| Controls (button, input, seg) | `card`, `control` (selected segment) or `primary` | 12 | none (primary: 0 8px 18px -10px primary) |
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

- **Lines and areas:** `strokeWidth={2.25}`, `type="monotone"`, `dot={false}`, `activeDot={{ r: 5, strokeWidth: 2.5, stroke: "var(--card)" }}`;
  area fill is a vertical gradient from the series colour at 24% to 0%; the last point always shows a dot.
- **Grid:** `<CartesianGrid vertical={false} strokeDasharray="3 4" stroke="var(--border)" />`.
  3 to 4 horizontal lines with round values (70'000, 75'000).
- **Axes:** `tickLine={false} axisLine={false}`, ticks 11px `muted-foreground`, y ticks formatted
  without decimals (`75'000`), x as `Nov` or `12.11.`.
- **Hover (crosshair):** one solid 1px vertical hairline (`foreground` at 28%) snaps to the nearest
  point; the active dot sits on the line. The tooltip (`MoneyTooltip`, glass-strong, radius 12, at
  least 168px wide) shows the date, the amount (15px, 640) and the change since the first point of the
  shown range with its percentage, in `gain`/`loss`. It is pinned to the top of the plot
  (`steadyTooltip`: `position.y = 0`, no animation), so it only slides sideways with the crosshair and
  never jumps up and down with the line. Stacked bars use a soft band cursor and `StackTooltipContent`
  (month, total, every series largest first with a line key).
- **Text in charts** wears text tokens (`muted-foreground` ticks, `foreground` direct labels), never a
  series colour.
- **Bars:** radius 5 (columns) or 7 (horizontal); horizontal category bars sorted descending with
  the value printed at the right; previous period as a 2px tick, not a second bar.
- **Running period** (current month) is hatched: pattern of the series colour at 35% with solid
  2.5px stripes at 45 degrees, and a caption says why.
- **Part of whole:** stacked bar (10 to 14px, 2px gaps) in entity colours with a labelled list; no donuts.
- **Area fill:** vertical gradient, series colour at 38% at the top, 10% at 65%, 0 at the base.
- **Portfolio value:** one area line, green or red by the range's direction (see 2b), y not from zero,
  3 gridlines. X ticks are the first point of each month (`monthTicks`), never the same month twice.
  Not stacked: composition is the allocation bar and the weight column.
- **Net worth:** same spec as the portfolio value line.
- **Mount animation is off** on every chart: a chart appears drawn, it never re-draws itself on each
  visit.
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
  dashed) as well as colour.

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
| route | 150 out, 260 in | ease-out | React `<ViewTransition>` keyed by route in the shell: the old page fades and lifts 4px, the new one rises 8px; the header crossfades in place; browsers without view transitions get the `app/template.tsx` fade |
| nav pill | 240ms | ease-out | sidebar, tab bar, settings tabs and every segmented control: the active fill slides to the new item (`motion` `layoutId`) |
| numbers | 520ms | ease-out cubic | figures (`Money` hero to sm) count from the old value to the new one, interruptible; the label always reads the real value |
| charts | 520ms | ease-out | lines draw in on first show and morph between ranges (recharts animation, off under reduced motion) |
| rows | 220ms | ease-out | rows that appear after a filter or a new month fade up 4px (`.row-in`); presses scale to .985 (`.press`) |
| overlays | 240 in, 160 out | ease-out | dialogs zoom from .97 and rise 8px, sheets slide 2.5rem, popovers 160 / 110 |
| skeleton | 220ms after 200ms | ease-out | loading shapes take their space at once and fade in late, so fast loads never flash |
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

## 14b. Overview, holdings and loading (December 2026)

- **The first screen answers three questions.** Default order: Net worth (8) and the month tile (4);
  "What December cost" (8, spending by category this month with last month beside each bar, every
  row opening Activity on that month and category, transfers, card bills and trips left out) and
  Upcoming payments (4); then Accounts, Budgets, Portfolio and Recent activity (6 each). Saved layouts
  get the spending card after the month tile.
- **Holdings** are grouped ETFs, Stocks, Other, each by weight under a subtotal line (value, weight,
  return and its percentage). The group comes from the symbol's classification; hand-priced
  (`private`) instruments are sorted by their name (ETF, UCITS, iShares, Vanguard and so on).
- **Loading.** Every route has a `loading.tsx` with the screen's own card shapes
  (`components/fp/page-skeletons.tsx`), shown the moment a link is tapped; the screen uses the same
  shapes while its data loads, so the hand-over does not jump. The tapped nav item is marked at once
  (`useNavTarget`), not when the route has loaded.
- **Spacing.** Sidebar items have 4px between pills and 12px side padding; the review count is a
  22px round badge centred on its row. Badges are 24px high with 10px side padding. Budget rows are two
  lines (name and amount, then the bar) with the status badge and what is left underneath.

## 14c. Page header (December 2026, round 2)

One compact row per page: the title, an optional short note beside it (the date on the overview, at
15px), the page's own actions (`PageActions`, portalled into the header) and the general Add only when
the page has no primary action of its own (Portfolio has Add trade). No intro sentences that restate
the title. The first card starts right below the row. Settings and Plan tabs sit in the shell, so their
pill can slide between routes.

## 15. Known gaps

- The month tile needs a payday setting and a spending plan per user (new settings fields).
- Safe to spend needs upcoming fixed items before payday from recurring expenses.
- Statement reconcile needs the statement total stored per card statement import.
- Desktop Edit layout: keep the current editor, restyled; the mockups show the default layout.
- Holdings are grouped by the broker's type (`instrument_type`, read from Saxo's Type column on import
  and backfilled with `backfill-instrument-types`); the name rule is only a fallback.
- Category colours: `rebalance-category-colors` gives the six most-spent categories slots 1 to 6 in
  rank order, so neighbours in a sorted list get neighbouring, validated hues.
