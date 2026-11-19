Belong introduces two strangers through AI agents and **private matching**. Each person is verified,
their agent helps them write an intent and a listing, and the listing is matched in a sealed
environment that shares nothing except a checked introduction. Private details can improve a match without ever being
revealed. Both people must say yes before they meet. The product promise is trust: perfect privacy
first, no spam and no fakes second, efficiency third.

This system **derives from the SuperFoundry design system** and follows its family contract
("Family: deriving a sibling system"). Type, shape, motion, spacing, token names, the sixteen
components and the content rules are SuperFoundry's, unchanged. Belong owns its colour: a new
white ground with cream as an accent, night ink, and three bright, friendly accent hues —
**coral**, **periwinkle** and **mint** — behind the family's accent roles.

**Family default overridden: the ground.** SuperFoundry builds on warm paper; Belong builds on
**white**, for a clean, open product, and uses cream (the family's paper, warmed) as an accent
surface rather than the page. The other defaults are kept, except that dark is now a full theme for the web app: the "A SuperFoundry
company" footer mark, the slab-and-pattern cover. One further departure is stricter contrast: every
text pair in the palette passes WCAG AA, on white and on cream.

Design for **trust between strangers**: calm, warm and plainly lit, like a well-run front desk rather
than a nightclub or a bank. Warmth comes from the people; restraint comes from the machinery
that protects them.

## Content fundamentals

Write plainly and calmly. Belong asks people for private things, so every sentence should lower the
temperature: say what happens, who can see it, and what the person controls. Prefer "Your
match will see your first name and your intent" to "We keep your data safe".

Address the reader as **you** — unlike SuperFoundry, Belong is a product for a person. Refer to the
company as "Belong", sparingly, and to the machinery by role: "your agent", "the Matchmaker agent",
"the Warden agent", "private matching". The agents are workers with a job and a boundary, never friends,
assistants or matchmaking magic. Say "your agent drafted this", never "AI magic".

The product is called **Belong** in all text: headlines, body copy, UI, page titles and legal
lines. The logo is the one exception: the wordmark is **Belong.**, with a full stop, and the stop
lives only there. In running text a stop after the name reads as the end of a sentence, so never
write it.

Name privacy exactly. Each field is **shown** or **hidden**; use those two words, everywhere, and no
synonyms for them ("secret", "public", "visible"). Say "hidden details are used for matching but never
shown", not "your data is encrypted". Never promise romance, chemistry or outcomes; promise process:
"both of you have to say yes", "no one is approached who didn't ask".

Call the machinery what it is. Matching happens in **private matching** — a sealed environment where
the Matchmaker agent reads every listing and nothing leaves except an introduction the Warden agent
has checked. In product copy say "private matching" or just "matching"; in technical copy, "the sealed
matching environment". Never dress it in a metaphor: no rooms, vaults, safes, locks or black boxes,
in words or in pictures.

Family rules hold: sentence case for headlines, buttons, labels and nav; all-caps only for small
eyebrow labels with `tracking-wider` ("HOW MATCHING WORKS"); no emoji, in copy or chrome.

Examples:

- Button: "Say yes", "Not now", "Withdraw listing" — a verb the person owns.
- Status: "Verified", "Matching", "Waiting on the other person", "Introduced".
- Error: "Intent rejected — too specific to one person. Describe a kind of person, not a person."

## Visual foundations

### Ground and theme

Build pages and the phone on **white**. `surface-app` and `surface-card` are pure white (`sf-paper-050`,
#FFFFFF): clean, open and quiet, so people and their words carry the warmth. There is no ground gradient —
`gradient-app` is kept for family compatibility and resolves to flat white.

**Cream is the accent surface.** `surface-raised` (`sf-paper-300`, #FAF2E4) brings warmth in where it
means something: a full-bleed section band, a highlight panel, the explainer of private matching, the
hover fill of ghost controls. Use it in blocks, not as a tint over everything — about one cream band
for every two or three white sections, and never two cream bands touching. `surface-sunken`
(toasted cream, `sf-paper-500`) is for chips and recessed wells. White cards on a cream band stand
out on their own; white cards on white need their 1px `border-subtle` and `shadow-sm`.

**The web app dashboard has its own surfaces**, quiet grays that hold white panels: a darker gray rail
(`surface-rail`) along the left edge, a light-gray sidebar (`surface-sidebar`), a gray ground
(`surface-ground`) behind the white panels (`surface-frame`), and a very light gray (`surface-profile`) for a
listing's profile and the concierge's message area. Cream stays an accent there too. See "Web app dashboard"
below for which token goes where.

**Dark is a full theme**, `dark` in `tokens.json` beside `light`, for the web app: a light and dark switch
that follows the system until the person picks one. It is built in neutral grays, darkest at the rail —
`surface-rail` #0B0B0B, `surface-ground` #121212, `surface-sidebar` #171717, `surface-frame` and
`surface-card` #1D1D1D, `surface-raised` #262626, `surface-sunken` #333333 — with text in `text-primary`
#F2F2F2, `text-secondary` #B8B8B8 and `text-tertiary` #A0A0A0, and hairlines of white at 7%, 12% and 24%.
Its one coloured fill is navy (`accent-navy`, #1E1F47): the selected listing row and the person's own
messages. Coral, periwinkle and mint are unchanged; periwinkle and mint text take their lighter 300 steps
(`text-ai`, `text-olive`) and coral text takes `sf-ember-300` (`text-accent`). Set `data-theme="dark"` or
`data-theme="light"` on the root to choose; `tokens/theme-dark.css` carries the same dark values for pages
that already link it. In light product UI the inverse moment is still `surface-inverse` (night ink) with
`text-inverse`: tooltips, toasts, and the one panel that explains private matching; in dark it is navy.

### Color

White, cream and night ink carry everything. Text is `sf-ink-*`, a near-black with a trace of
periwinkle (`text-primary` #181727, 17.6:1 on white, 15.9:1 on cream); surfaces are `sf-paper-*`.
Every contrast figure below is the lower of the two, measured on cream.

Three accents, with the family's strict division of labour: **coral is the human hand, periwinkle is
the agents and private matching, mint is what is live.** All three are bright and warm-hearted on
purpose: Belong should feel like meeting someone kind, not like signing a form.

| Role | Belong hue | Default | Text on cream | Means |
| --- | --- | --- | --- | --- |
| `accent-default` | **Coral** — warm, sunny | `sf-ember-400` #FA7652 | `text-accent` #B73C18, 5.1:1 | A person acting: say yes, connect, approve |
| `accent-ai` | **Periwinkle** — clear, gentle | `sf-azure-400` #787FE8 | `text-ai` #5354C7, 5.5:1 | The agents and private matching: drafts, proposals, hidden data |
| `accent-olive` | **Mint** — fresh | `sf-olive-400` #53D1AB | `text-olive` #1B735B, 5.2:1 | Live status: verified, matching, introduction open |

- **Coral** (`accent-default`) is the only action colour — one primary Button per screen, the
  active and selected states. It is bright, so the label on it is night ink (`text-on-accent`,
  6.5:1). Hover lightens to `accent-hover` (`sf-ember-300`, 9.0:1) and press settles to
  `accent-active` (`sf-ember-500`, 5.5:1). Where coral must stand alone on white or cream as a line —
  `border-accent`, `focus-ring` — it deepens to `sf-ember-600` (3.6:1).
- **Periwinkle** (`accent-ai`, `text-ai`) marks anything the agents produced or hold: "Agent draft"
  badges, a Matchmaker proposal, the private-matching explainer, and every **hidden** field.
  Periwinkle is never a call to action.
- **Mint** (`accent-olive`, `text-olive`) marks live, trustworthy state: a verified person, a
  listing live for matching, an open introduction. At most once per screen; it means something
  because it is rare. The fill is light (1.7:1 on cream, 1.9:1 on white), so a mint dot or chip always carries its
  word in `text-olive`.

The accents must not blur. Never use periwinkle or mint for a button or an interaction state; never
use coral to label agent output. Coral and the error red are kept far apart in lightness — error is
deep crimson (`sf-signal-error` #A4283A) and always travels with a word — and mint sits much lighter
than the success green.

Known gap from the shared components: a few of them draw a thin coral line on white at
`accent-default` (the Tabs underline, a checked Checkbox or Radio border), which is 2.7:1 on white — under
the 3:1 floor for a meaningful mark. The fill and the label still carry the state; fix it in the
family bundle, not here.

Token names are the family's. `sf-ember-*` holds coral, `sf-azure-*` holds periwinkle and
`sf-olive-*` holds mint, so anything written against SuperFoundry runs here unchanged. In prose and design files,
call the hues by their Belong names.

Status colour never travels alone: `text-success`, `text-warning` and `text-error` (all at least
5.5:1 on cream) go with a word, and the `sf-signal-*` values are the mark or fill, never the label.
The `sf-char-*` grey ramp is for single-ink marks and inverse UI; its one surface is `sf-char-100`, the
web app's light rail (`surface-rail`), which also tints `surface-sidebar`, `surface-ground` and
`surface-profile`. The dark theme's grays are neutral values of their own, set on the semantic tokens, not
`sf-char-*` steps.

### Web app dashboard

The web app is panels in a frame. Name the surface by its job, in both themes:

| Part | Token | Light | Dark |
| --- | --- | --- | --- |
| Rail (the B. mark, the two tabs, the light and dark switch) | `surface-rail` | #DDDDE2 | #0B0B0B |
| Inactive rail tab | `surface-sidebar` | #F5F5F6 | #171717 |
| Active rail tab, joined to the column beside it by a `border-subtle` divider | `surface-frame` | #FFFFFF | #1D1D1D |
| Listings column and its header and foot | `surface-frame` | #FFFFFF | #1D1D1D |
| Selected listing row | `surface-selected` | #F5F5F6 with `border-subtle` | navy #1E1F47, no edge |
| Ground behind the panels | `surface-ground` | #F0F0F2 | #121212 |
| Panels (a listing's frame with its shared header over its matches and profile, the concierge, Found) | `surface-frame`, `border-default`, `radius-lg`, `shadow-sm` | #FFFFFF | #1D1D1D |
| A listing's profile, and the concierge's message area | `surface-profile` | #FAFAFB | #1A1A1A |
| Concierge header | `surface-frame`, its title in `text-ai`, the window edged in `border-ai` | #FFFFFF | #1D1D1D |
| Your own message | `surface-bubble-me`, label `text-primary` | gray `sf-char-100` #DDDDE2 | navy #1E1F47 |
| An agent's message | `surface-bubble-agent`, label `text-primary` | periwinkle wash | #333333 |
| The other person's message | `surface-bubble-them`, label `text-primary` | cream #FAF2E4 | #333333 |

Keep text off the rail: it carries the mark and icons, and `text-tertiary` misses 4.5:1 on its light gray.
In dark, every text colour passes 4.5:1 on every dark surface, the gray bubbles (#333333) included. Panels are separated by the ground between them, `space-2` wide, never by a
heavier border. The selected row is the only navy in the sidebar; coral stays the one action colour.

### Privacy, visually

Hidden and shown are the product, so they have one fixed look, built from existing components and
tokens. No new component is needed.

- **Shown field** — the value in `text-primary` on `surface-card`, with a neutral `Badge` reading
  "Shown". It looks like ordinary content because it is.
- **Hidden field** — the value in a `surface-sunken` well with a 1px `border-ai` hairline, a
  `Badge tone="ai"` reading "Hidden", and the note "Used for matching, never shown" in `text-ai`. Only its owner
  ever sees the value. Everyone else sees nothing: not a blur, not a row of dots, not a count.
- **Sensitive fields** start hidden and off; the UI says so in words ("Hidden by default").
- **Mutual reveal** is an action, so it is coral: a primary Button "Reveal to each other", with the
  line "Nothing is shown until you both choose this."
- **Warden receipts** are mono readouts in `text-tertiary` (`mono-s`): check, result, timestamp,
  hash — never content.

### Type

The family's type, unchanged. **Manrope** (`display`) for display and headlines, **Archivo**
(`body`) for body and UI, **IBM Plex Mono** (`mono`) for readouts: receipts, timestamps,
identifiers. Scale: `display-xl` to `display-s`, `heading-l/m/s`, `body-l/m/s`, `label`, `caption`,
`mono-m`, `mono-s`. Display sizes are fluid and set with `tracking-tight`. Eyebrows are `label` plus
`tracking-wider`, uppercase, in `text-accent`. Hold body copy to `content-narrow` (720px).

**Accent-word drop.** One word per headline may carry a hard copy of itself in an accent,
`0.04em 0.04em 0`, behind the ink: `shadow-text-ember` (coral — the human side: "Both say *yes*"),
`shadow-text-azure` (periwinkle — the agents or private matching: "Your *agent* drafts"), `shadow-text-olive`
(mint — something live: "*Verified*"). Belong draws the drop from each accent's light 300 step so it
reads as a warm echo, not a second word. At `display-s` or larger, on white or cream, never on body copy,
buttons or labels, never two colours in one line.

### Spacing and layout

The family's: a 4px base unit, `space-1` to `space-40`, `content-max` 1200px, `content-narrow`
720px, and the doubled left margin for chapters and hero content. The mark sits 26px from the
top-left. Give sections room: `space-24` to `space-40` between them. A form about private details
should breathe; never pack a listing editor tight.

The family's 2px left rule (`border-default`, 22px into the margin) is rare in Belong: at most once
per page, beside the hero's lede, and most pages skip it. A friendly product reads better with open
whitespace than with lines down the side, so never put the rule on cards, lists, quotes, form
groups or sidebars, and never on neighbouring sections. If in doubt, leave it out.

### Borders, radii and shadows

The family's: square by default, `radius-sm` (2px) to `radius-lg` (6px) on small controls,
`radius-md` at most on cards and dialogs, `radius-pill` for status chips alone. Separate surfaces
with hairlines (`border-subtle`, `border-default`, `border-strong`, the 2px `border-accent`).
Belong's shadows are tinted with night ink and kept light — `shadow-sm` at rest, `shadow-md` on
hover and on Dialog — and `shadow-glow-accent` is the one glow, warm coral on a focused action.

### Motion and states

The family's: `ease-standard` and `ease-press`, `duration-fast` for hover colour, `duration-base`
for controls, `duration-slow` for cross-fades; no spring, no bounce. Press scales to 0.97 and shifts
to `accent-active`. Nothing about trust should feel playful in motion: proposals arrive with a
cross-fade, never a pop.

### Texture, imagery and overlays

Belong has **no texture yet**; the 45° hatch belongs to SuperFoundry and is not used here. No
photography or banner art has been supplied. When it is, it should show real, unposed people in warm
daylight, faces turned slightly away or partly out of frame: privacy is part of the picture. Avoid
couples-at-sunset romance, stock handshakes, padlocks, shields, glowing circuits and anything that
reads as surveillance.

Keep transparency narrow: `surface-overlay` behind a modal, `surface-nav-blur` for the scrolled
nav. This is not a glassmorphism system.

## Logo and brand assets

The logo is the wordmark **Belong.**: Manrope 700 in night ink, closed by a **round coral stop**. The
stop is the only place the full stop appears — in all text the product is "Belong" (see Content
fundamentals). It is the one mark Belong has; never redraw it, retype it or rebuild it from the font.
Use the files in the `logo` asset group.

| File | Use |
| --- | --- |
| `belong-wordmark-ink.svg` | The default: night-ink letters, coral stop, on white or cream |
| `belong-wordmark-cream.svg` | On night ink and dark photography: cream letters, coral stop |
| `belong-wordmark-small-ink.svg`, `-small-cream.svg` | Below 40px tall (nav bars, footers, email): the stop is drawn 15% larger so it survives at small sizes |
| `belong-wordmark-mono-ink.svg`, `-mono-cream.svg` | One colour only (print, embossing, partner pages that forbid colour): the stop takes the letter colour |
| `belong-icon.svg` | App icon, favicon and avatar: a cream "B" with a larger coral stop on a night-ink tile with rounded corners (21% radius) |

How it is built, for anyone who must reproduce it at a size the files do not cover:

- **Letters:** Manrope 700, tracking `-0.02em`, with three optical corrections — `B`→`e` opened by
  `0.018em`, `l`→`o` closed by `0.022em`, the stop pulled toward the `g`.
- **Stop:** a circle, not the font's square full stop: `0.169em` across, sitting on the baseline,
  `0.035em` after the `g`'s advance; `0.195em` in the small version. Always `sf-ember-400` coral
  (#FA7652) except in the mono files.
- **Icon:** Manrope 800 `B` at 57% of the tile, cream (`sf-white`) on `sf-ink-900`, with a `0.221em`
  coral stop set `0.075em` away — bigger and looser than in the wordmark so it reads at 16px.

Rules: keep clear space of one stop-width on every side, and more is better; never set the wordmark
smaller than 16px tall (use the icon instead); never recolour the letters coral or the stop anything
but coral or the letter colour; never place it on periwinkle, mint or coral fills; never add a
tagline inside the lockup. The family `AlephLogo` machinery is not used yet: the files above are the
source of truth until the logo gets a live config.

The family mark — "A SuperFoundry company" in `mono-s`, `text-secondary` — sits in every footer and on
the closing deck slide.

## Iconography

As in the family: **Lucide** as the substitute set, used sparingly for nav affordances, form feedback
and small chrome, never as decoration. Emoji and unicode symbols are never icons. Belong adds one
caution: do not use lock, shield or eye icons as reassurance. Say in words what is hidden and shown.

## Components

The sixteen family components, unchanged, exported on
`window.SuperintelligenceFoundryDesignSystem_07c936` (the family namespace, kept so code moves
between siblings): **Core** — Button, IconButton, Badge, Tag, Card; **Forms** — Input, Select,
Checkbox, Radio, Switch; **Feedback** — Tooltip, Toast, Dialog; **Navigation** — NavLink, Tabs;
**Brand** — Starfield. They style themselves from the tokens, so load `tokens.css` before
`bundle.js`; only the colour behind them changed.

House rules:

- One `primary` Button per screen, and on a proposal it is always the person's yes. "Not now" is
  `secondary`, never hidden or shamed.
- `Badge tone="ai"` for anything an agent drafted or holds, including hidden fields;
  `Badge tone="olive"` for verified and live; `Badge tone="success"` for an introduction made.
- `Tag` (square) for intent facets and filters ("Weekends", "Climbing", "Osaka"); `Badge` (pill)
  for status.
- `Dialog` for anything irreversible (withdraw a listing, reveal a detail), with the consequence
  written in the body.
- `Toast` is the one place with a coloured left border; content cards never get one.
- `Starfield` is optional, one per page as a hero ground, never behind a form.

Intentional additions: none yet. A listing editor, a proposal card or a matching explainer should first be
composed from Card, Badge, Tag and Button, and only proposed as a component once it repeats.

## Family

Belong is a SuperFoundry company. Kept identical: type and font files, the type scale, spacing,
radius, shadow shapes, timing, every token name, the sixteen components and their guidelines,
casing and the no-emoji rule. Belong owns every colour value, the logo (the Belong. wordmark), imagery
(none yet), voice. Family default overridden: the ground is white, with cream as an accent surface. Family defaults
kept: the footer family mark, the slab-and-pattern cover. Compared against SuperFoundry's `tokens.json`: no token is missing or
renamed (93 colour, 19 spacing, 6 radius, 9 shadow, 4 other, 3 font-weight, 3 line-height, 4
letter-spacing, 5 timing). Belong adds ten colour tokens for the web app and its dark theme: `surface-rail`, `surface-sidebar`,
`surface-ground`, `surface-frame`, `surface-profile`, `surface-selected`, the three `surface-bubble-*` and
`accent-navy`.

## Substitutions and open gaps

- **The palette is a first proposal**, made without brand input: coral, periwinkle and mint were
  chosen to read as bright, friendly and trustworthy, and to stay apart in lightness. A first, more
  muted version (clay, dusk, tide) was set aside as too damp. Treat it as a draft to react to.
- **No imagery or texture yet.** The logo is final (the `logo` asset group); photography and a texture are still to come.
- **Fonts are the family's substitutes** (Manrope, Archivo, IBM Plex Mono); if SuperFoundry licenses
  brand faces, Belong moves with it.
- **Sample copy** in the type specimens and component previews was rewritten in Belong's voice; the
  components themselves are untouched.
- **Not carried over** from SuperFoundry: the marketing Index kit, partner logos, the
  slipstream banner, analytics notes and the 45° hatch, all of which belong to superfoundry.dev.
- The guideline cards under `guidelines/` were copied from the family and recoloured; the coral,
  periwinkle and mint scale cards replace the ember, azure and olive ones.
