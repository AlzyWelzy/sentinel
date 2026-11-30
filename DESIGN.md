# Design

Sentinel looks **calm and precise**: neutral surfaces, one typeface, thin borders, and colour only where it carries meaning (status). The reference points are tools like Linear and Vercel, not dashboards full of chrome. Tokens live in `web/src/app/globals.css`; components in `web/src/components/ui.tsx`.

## Surfaces

- **Light:** page `--bg #fafafa`, cards `--panel #ffffff`, subtle fills `--panel-2 #f4f4f5`, borders `--line #e4e4e7` and `--line-2 #d4d4d8`.
- **Dark:** page `#0a0a0b`, cards `#111113`, fills `#18181b`, borders `#27272a` and `#3f3f46`.
- Cards are a 1px border, 8px corners (`rounded-lg`) and a barely-there shadow (`shadow-card`). Popovers and the mobile menu use `shadow-pop`. No gradients, glass, glow or decorative backgrounds.
- Controls (buttons, inputs, selects) are 36px tall with 6px corners (`rounded-md`). Badges and status dots are round.

## Type

- **Inter** for everything (`--font-sans`), in sentence case. No uppercase labels, no letter-spaced caps, no condensed faces. `font-plate` is kept only as an alias of the sans face so stray class names are harmless.
- **JetBrains Mono** (`font-mono`) only for things people copy or compare character by character: commands, IDs, hashes, log lines. Numbers in tables use `.tabular` (tabular figures) in Inter.
- Page titles: `text-2xl font-semibold tracking-tight`. Card titles: `text-sm font-semibold`. Table headers: `text-xs font-medium text-ink-3`.
- Hostnames, organisation names and log lines always show exactly as written.

## Colour

Neutrals do the work; colour means status.

| Role | Light | Dark |
|---|---|---|
| text (`ink`, `ink-2`, `ink-3`) | `#18181b`, `#52525b`, `#696971` | `#fafafa`, `#a1a1aa`, `#8a8a93` |
| ok | `#116b34` | `#4ade80` |
| warning | `#9a4a06` | `#fbbf24` |
| bad | `#c81e1e` | `#f87171` |
| idle | `#a1a1aa` | `#71717a` |
| links, focus, maintenance (`brand`) | `#1f5bd6` | `#60a5fa` |

Text colours meet WCAG AA (4.5:1) on `bg`, `panel` and `panel-2`, and on the 10% tints badges use. Status never relies on colour alone: badges carry the word.

The primary button is solid ink (`bg-ink text-bg`), which inverts in dark mode. Chart series use their own palette (`chart.tsx`), kept apart from the status colours.

## Components

- `Button`: primary (ink), secondary (bordered card), ghost, danger.
- `Badge`: a small round-ended tag with a 10% tint of its tone and the word.
- `Dot`: an 8px round status dot. It never blinks.
- `Meter`: a thin rounded bar; the bar turns amber or red past its thresholds.
- `Card`, `PageHeader`, `Stat`, `Table`, `Notice`, `Empty`, `ErrorState`: plain containers with no ornament.
- `Logo`: a pulse line in an ink rounded square. The PWA icons in `web/public/icons` match it.

## Email and pages outside the app

Emails and the few pages the API serves itself follow the same system.
- **Layouts:** emails share one layout, built in two places that must stay in step.
  - `alerter/emailhtml.go` builds alerts (including grouped "not reporting"), contact verification codes and tests.
  - `api/app/services/email_layout.py` builds account emails, the digest and the monthly report.
- **Look:** the logo and "Sentinel" sit above one bordered white card on `#fafafa`.
  - Status is a soft-tinted label with a dot.
  - A primary button is ink; a secondary button has a border.
  - Small muted footer text says why the email was sent.
- **Markup:** tables and inline styles so Gmail, Outlook and Apple Mail agree. A `<style>` block adds dark mode and phone padding where the client supports it. Everything still reads without it.
- **Escaping:** text from customers' servers is escaped everywhere: `html/template` in Go, the helpers in Python.
- **Pages:** the acknowledge and snooze pages from alert links (`api/app/routes/ack.py`) and status pages on customers' own domains (`public_status_html` in `api/app/routes/statuspages.py`) use the same tokens, with dark mode.

## Motion

Quiet and quick: `--ease-out: cubic-bezier(0.23, 1, 0.32, 1)`, 150 to 220ms.
- Buttons press to `scale(0.98)`.
- The mobile menu slides in (`.drawer`, `@starting-style`).
- Nothing animates on its own: no blinking, pulsing or looping effects. Reduced motion is honoured globally.

## Don't

Uppercase or letter-spaced labels, metaphors (electrical panels, terminals, radar), gradient text, glow, heavy rules under titles, colour for decoration, or more than one typeface for prose.
