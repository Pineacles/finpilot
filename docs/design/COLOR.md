# Finpilot colour analysis

> **December 2026 revision: cobalt glass replaces graphite and iris.** The owner found the iris world
> flat and violet ("I liked the old colors so much more than this plain violet") and asked for the
> July colours back, evolved. What changed, and why:
>
> - **Accent:** cobalt `#2f5bff` (light) and `#7a95ff` on deep navy `#070810` (dark), the July
>   values, now with the November contrast rules (white on cobalt 5.17:1).
> - **Kind chips:** card header and account chips are tinted by what they are about: net worth green,
>   investments orange, cards red, banks cobalt, budgets amber, bills teal. Data identity stays on dots.
> - **No mesh:** the page is one flat colour. The July corner glows and the November mesh are both gone;
>   colour lives in the chips, the data and the value lines instead of in decoration.
> - **Data hues:** cobalt, amber, teal, coral, violet, rose, validated with the dataviz script in both
>   themes. Gain and loss are plain green and red, and value lines take them by the range's direction.
> - **Dark-mode controls:** a raised `--control` fill for selected segments and a light switch knob, so
>   nothing reads as an empty black pill.
>
> The current tokens are in `DESIGN.md` section 2 and `src/app/globals.css`. The analysis below is the
> November record and describes the system this revision replaced.


Why the last round reads as "many weird ugly combinations", what premium finance products do
instead, three coherent systems, and the one chosen. The systems are rendered side by side, in
light and dark, in `colors.html`. The choice is applied in `refined.html` and `DESIGN.md`.

Every number here was measured, not estimated: OKLCH from the hex values, hue counts and contrast
from computed colours in the browser (Playwright, Chromium), categorical checks with the dataviz
validator (`validate_palette.js`).

## 1. Diagnosis of the previous version

### What was on screen

| Token | Light | OKLCH (L C H) | Dark | OKLCH (L C H) |
|---|---|---|---|---|
| primary, chart-1 (cobalt) | `#2f5bff` | 0.55 0.247 266 | `#6585fb` | 0.65 0.178 270 |
| accent-foreground | `#1f45d6` | 0.47 0.224 266 | `#b4c3ff` | 0.83 0.086 274 |
| chart-2 orange | `#eb6834` | 0.67 0.175 41 | `#e06a35` | 0.66 0.162 43 |
| chart-3 teal | `#0f9e8f` | 0.63 0.110 183 | `#1aa892` | 0.66 0.116 179 |
| chart-4 violet | `#8b4fd8` | 0.57 0.201 300 | `#9879e6` | 0.65 0.159 295 |
| chart-5 amber | `#d99a00` | 0.73 0.151 79 | `#bb8710` | 0.66 0.133 80 |
| chart-6 magenta | `#d1407f` | 0.60 0.189 358 | `#e0558f` | 0.65 0.181 358 |
| gain | `#0b6e2f` | 0.47 0.128 149 | `#4ade80` | 0.80 0.182 152 |
| loss | `#b91c1c` | 0.51 0.190 28 | `#f87171` | 0.71 0.166 22 |
| warning | `#8a4206` | 0.46 0.116 52 | `#fbbf24` | 0.84 0.164 84 |
| swipe Split | `#6243d6` | 0.51 0.212 286 | same | |
| brand mark gradient end, mesh | `#8b5cf6`, `#22d3ee` | 0.61 0.219 293, 0.80 0.134 212 | | |
| background | `#eef0f5` | 0.96 0.007 269 | `#070810` | 0.14 0.018 277 |

### What is wrong, concretely

1. **Too many hues, everywhere.** On the dashboard mockup the browser finds 9 hue families (20 degree
   bins, chroma above 0.045) in 135 coloured text, fill and stroke instances; the portfolio has 6.
   After the change the dashboard paints 71 coloured instances (half), and every one of them is
   a data mark, a status or the accent.
2. **No common lightness or chroma.** The six series range from chroma 0.110 (teal) to 0.247
   (cobalt), a factor of 2.2, and from lightness 0.55 to 0.73. The cobalt shouts, teal looks washed
   out next to it, amber floats 0.18 above blue and fails 3:1 on the card (2.33:1). Colours from
   different saturation worlds side by side is exactly what reads as "weird combinations".
3. **Clashing pairs.** Cobalt with orange (two near-maximum chroma complements, the loudest pair in
   the set, and they sit next to each other in the allocation bar and the net worth split). Violet
   (H 300) beside magenta (H 358) beside loss red (H 28): three saturated purples and reds in a row.
   Amber (H 79) next to warning brown (H 52) next to orange (H 41). Teal (H 183) next to gain green
   (H 149). Several series looked like status colours, so the eye could not tell "category" from
   "warning".
4. **Colour as decoration.** Every card header chip had a colour (Accounts blue, Budgets teal,
   Upcoming amber, Portfolio violet, Recent orange), every row avatar was tinted by category or
   account type, every date chip was amber, every review tag had its own colour, the live pill was
   green, buy markers were green, dividends amber. When everything is coloured, colour stops
   meaning anything and the screen looks busy.
5. **Light and dark problems.** Dark background `#070810` is a blue-black (H 277, C 0.018), which
   makes every warm series look muddy. Dark gain `#4ade80` at chroma 0.182 glows neon and is the
   loudest thing on a dark dashboard, louder than the net worth figure. The brand cobalt and the
   mesh violet and cyan are three more hues that appear nowhere else.

The previous palette did pass the validator (light worst CVD Delta E 12.1, normal 25.9), so this
was never an accessibility problem. It was a harmony problem: hues picked for distance alone, at
uneven strength, and then spread over every surface.

## 2. What premium finance and product apps converge on (2026)

From current fintech references (the `ui-ux-pro-max` palette data for personal finance, banking
and premium brands, plus the dataviz method):

- **A restrained neutral base.** Near-white or near-black with almost no chroma (0.003 to 0.01).
  The surfaces carry no hue of their own; the glass and the mesh do the atmosphere.
- **One signature accent.** One hue for everything you can act on or that is selected. Premium
  sets favour a deeper, less saturated accent (indigo, ink, petrol, bronze) over a bright primary
  blue, which reads as "link" rather than "brand".
- **A data palette as a set, not a list.** Equal OKLCH lightness and chroma, hues spaced around
  the wheel, so no series dominates; or a deliberate analogous family stepped in lightness.
  Slot 1 is often the accent hue at data strength, which ties charts to the brand.
- **Gain and loss tuned to the palette.** Same chroma world as the data, deep enough for text,
  never neon in dark mode, always with a sign or arrow.
- **Colour only where it means something.** Icons, chips, avatars and tags are neutral; status
  and data carry colour.

## 3. Three systems

All three keep the Refined glass layout, glass material, Geist and both themes. Swatches and
the same sample (net worth card, holdings line chart, category bar list, buttons, badges, rows)
are in `colors.html`, light and dark side by side.

### 1. Graphite and iris (recommended)

Cool graphite neutrals, one softened iris accent instead of the cobalt, six data hues at one
lightness and one chroma.

| Role | Light | Dark |
|---|---|---|
| background / foreground | `#f1f2f6` / `#16171e` | `#0a0b0f` / `#f3f3f6` |
| muted-foreground | `#595a64` | `#aaacb5` |
| primary (iris, OKLCH 0.50 0.151 287) | `#6050b3` | `#aca7f1` |
| accent-foreground | `#51429c` | `#cac8f7` |
| data 1 to 6 (iris, ochre, teal, clay, steel, rose) | `#807dc3 #a97e33 #06999a #ba714f #528ac3 #b76a89` (L 0.62, C 0.105) | `#8b88d3 #b7893b #12a7a7 #ca7b57 #5b97d3 #c77596` (L 0.66, C 0.11) |
| gain / loss / warning | `#02613b` / `#9e2729` / `#78490b` | `#6dd39c` / `#ed807e` / `#e5ba6f` |
| pending | muted-foreground plus the dashed shape | same |
| glass | `rgba(255,255,255,.58)` | `rgba(34,35,43,.46)` |
| mesh | iris 14%, steel 8%, sand 10% | iris 17%, steel 8%, sand 5% |

Validator (adjacent pairs, composed card surface `#fafafd` / `#191922`): light worst CVD Delta E
9.3, normal vision 16.6, all six at least 3:1; dark CVD 9.6, normal 17.4, all at least 3:1.
Every check passes. All-pairs (scatter-like views): slots 1 to 3 sit at 6.6 light and 7.2 dark,
in the warn band, so a scatter direct-labels its series.

### 2. Ink and paper

Warm paper neutrals and no brand hue at all: the accent is the ink itself (`#1b1916` light,
`#f1f0ed` dark). Colour appears only in charts, as six dusty hues (slate, terracotta, teal, ochre,
plum, olive at chroma 0.106 with small lightness steps), and in gain and loss.

The calmest and most "private bank" of the three, but: validator worst CVD Delta E 6.9 in both
themes (the 6 to 8 floor band, so direct labels are mandatory on every chart), ochre and olive
2.80:1 and 2.93:1 on the light card. And the owner said earlier that charts lacked colour and
everything felt the same; ink-only interaction risks that again.

### 3. Stone and petrol

Warm stone neutrals with a deep petrol accent (`#016774` light, `#6bc0cf` dark). The data
palette is a deliberate analogous sweep of cool hues (petrol, indigo, mint, plum, steel) stepped
in lightness, with sand as the one warm counterweight.

Distinctive and calm, passes the validator (light CVD 11.8, normal 16.1; dark CVD 13.0, normal
18.1), but mint and sand fall to 2.12:1 and 2.41:1 on the light card, mint sits one step from gain
green (a series that looks like "profit"), and petrol moves the app further from the cool look
the owner said they like.

## 4. Recommendation: graphite and iris

- **It keeps what the owner likes.** Glass over a soft cool mesh, Geist, light and dark; only the
  cobalt goes. The accent drops from chroma 0.247 to 0.151 and turns slightly toward violet, so it
  reads as a tinted ink, not a link blue.
- **One accent, one family.** Primary button, active nav, selected segment and row, links, the
  month tile, the net worth and portfolio value lines, slot 1 of the data palette and the mesh are
  all hue 285 to 287. The app has one colour identity instead of six.
- **The data hues are equals.** One lightness, one chroma. Iris and ochre open the set as a calm
  cool and warm pair; nothing in the set is as loud as the old cobalt or orange.
- **It is the only one that passes every check outright** in both themes, and every series keeps
  3:1 on the card.
- **Gain and loss belong to it.** Light gain L 0.435 C 0.105 and loss L 0.465 C 0.155 (dark enough
  for 4.5:1 even straight on the mesh); dark gain chroma 0.125 instead of 0.182.

## 5. Usage rules

| Colour carries meaning | Stays neutral |
|---|---|
| Chart marks, legends, the allocation bar, the net worth split bar | Card header chips: muted fill, muted icon |
| 8px dot before a category name; 10px corner dot on a holding's ticker chip | Row avatars and initials: muted fill, foreground letter |
| Gain and loss amounts (always with + or minus, or an arrow) | Date chips |
| Status badges with a word and an icon: On track, Close, Over, Balanced, Gap | Review kind tags, Transfer badge, the live pill (its dot is the only colour) |
| The accent: primary action, focus ring, active nav, selected segment and row, links, count badge, month tile tint | Account icons, trade markers (ink circles and squares), goal icons |
| Budget bars: accent fill; warning fill when Close; hatched loss end when Over | Text: never painted in a series colour |

- One tinted delta pill per card, for the card's main change. Changes in rows and tables are
  plain gain or loss text.
- Buy and dividend markers are ink, not green and yellow: buying is not a gain.
- Swipe actions: Category in the accent, Split in ink (`foreground` fill, `background` label).
- Colour follows the entity, never the rank. A seventh holding folds into "Other" (`chart-muted`).

## 6. Contrast, measured in the browser

Labels composed over every background layer up to their screen, then over the theme background
plus the strongest mesh blob (the worst case). Lowest instance per element, on `refined.html`
after the change.

| Element | Light | Dark |
|---|---|---|
| Primary button | 6.37:1 | 8.95:1 |
| Outline button | 17.14:1 | 14.94:1 |
| Ghost button | 5.22:1 | 7.36:1 |
| Destructive button | 4.78:1 | 5.21:1 |
| Badge On track | 4.79:1 | 7.22:1 |
| Badge Close | 4.74:1 | 7.08:1 |
| Badge Over | 4.78:1 | 5.38:1 |
| Badge Pending | 5.22:1 | 7.36:1 |
| Badge Transfer (neutral) | 4.80:1 | 6.52:1 |
| Badge accent (to review) | 5.50:1 | 8.17:1 |
| Live pill | 4.80:1 | 6.31:1 |
| Change pill | 6.00:1 | 7.39:1 |
| Segmented control, selected / unselected | 7.63:1 / 4.80:1 | 10.46:1 / 6.31:1 |
| Chart axis labels | 6.56:1 | 7.36:1 |
| Chip letters (row initials, tickers) | 12.54:1 | 10.14:1 |

The lowest light values are the labels that sit straight on the mesh without a card (the system
specimen, Sign out on the phone settings page); on cards the same badges measure 5.9:1 or more.
The full per-element table for all three systems is at the end of `colors.html` (worst of all
three systems, both themes: 4.85:1).

## 7. What changed in refined.html

- Tokens replaced with graphite and iris (shadcn names unchanged), mesh retinted, brand mark in
  the accent instead of the cobalt to violet gradient.
- Decorative colour removed: neutral card chips, avatars, account icons, date chips, review tags,
  live pill, goal chips, trade icons; budget and goal bars in the accent with status colour only
  when Close or Over; ink trade markers; swipe Split in ink.
- Net worth, statistics and portfolio value lines in the accent; categories and holdings keep their
  data colours in charts, legends and a small dot.
- Portfolio rebuilt as a bento: one value line (not stacked), a holdings table with weight bars, and
  a selected holding card (price chart with range switch, buys and dividends, average cost, position
  value, cost, profit and loss, latest trades). VWRL is selected by default; a second mockup shows
  NOVN selected. The desktop side sheet is gone; the phone keeps the full-height sheet as Details.
