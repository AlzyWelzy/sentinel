# ruff: noqa: E501 -- inline email markup
"""The HTML layout every email the API writes shares: account emails, the
digest and the monthly report.

It's the same layout the alerter uses for alerts (alerter/emailhtml.go): the
web app's calm look (DESIGN.md) in table markup with inline styles, so Gmail,
Outlook, Apple Mail and phones agree, plus a <style> block for dark mode and
phone padding where the client honours it. Keep the two in step.

Every helper escapes the text it's given; only the `*_html` arguments are
trusted markup built from these helpers.
"""

from collections.abc import Sequence
from html import escape
from typing import Literal

from app.config import settings

Tone = Literal["bad", "warn", "ok", "info", "idle"]

# Light colours inline; the <style> block swaps them in dark mode.
INK, INK2, INK3 = "#18181b", "#52525b", "#696971"
LINE, LINE_SOFT, SOFT = "#e4e4e7", "#f0f0f2", "#fafafa"
TONES: dict[str, tuple[str, str]] = {  # name → (text and dot, tint)
    "bad": ("#c81e1e", "#fbeaea"),
    "warn": ("#9a4a06", "#f7efe6"),
    "ok": ("#116b34", "#e8f2ec"),
    "info": ("#1f5bd6", "#eaf0fc"),
    "idle": ("#52525b", "#f4f4f5"),
}
SANS = "Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
MONO = "'JetBrains Mono',ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"

STYLE = """body{margin:0;padding:0}
@media (max-width:620px){.wrap{padding:24px 12px!important}.pad{padding-left:24px!important;padding-right:24px!important}.stat{display:inline-block!important;box-sizing:border-box;width:50%!important;border-left:0!important;padding-left:0!important}}
@media (prefers-color-scheme:dark){
.bg{background:#0a0a0b!important}
.card{background:#111113!important;border-color:#27272a!important}
.ink{color:#fafafa!important}.ink2{color:#a1a1aa!important}.ink3{color:#8a8a93!important}
.line{border-color:#27272a!important}
.soft{background:#18181b!important;border-color:#27272a!important;color:#d4d4d8!important}
.btn{background:#fafafa!important;border-color:#fafafa!important}.btn a{color:#09090b!important}
.btn2{background:#111113!important;border-color:#3f3f46!important}.btn2 a{color:#fafafa!important}
.t-bad{background:#2b1515!important;color:#f87171!important}.d-bad{background:#f87171!important}.c-bad{color:#f87171!important}
.t-warn{background:#2a2110!important;color:#fbbf24!important}.d-warn{background:#fbbf24!important}.c-warn{color:#fbbf24!important}
.t-ok{background:#10261a!important;color:#4ade80!important}.d-ok{background:#4ade80!important}.c-ok{color:#4ade80!important}
.t-info{background:#111f36!important;color:#60a5fa!important}.d-info{background:#60a5fa!important}.c-info{color:#60a5fa!important}
.t-idle{background:#18181b!important;color:#a1a1aa!important}.d-idle{background:#71717a!important}.c-idle{color:#a1a1aa!important}
}"""


def app_url(path: str = "") -> str:
    return f"{settings.PUBLIC_APP_URL.rstrip('/')}{path}"


def _logo() -> str:
    if not settings.PUBLIC_APP_URL:
        return ""
    return (
        f'<img src="{escape(app_url("/icons/icon-192.png"), quote=True)}" width="22" height="22" '
        'alt="" style="display:inline-block;width:22px;height:22px;border:0;'
        'vertical-align:middle;margin-right:8px;">'
    )


def row(inner_html: str, top: int = 24) -> str:
    """One padded block of the card."""
    return f'<tr><td class="pad" style="padding:{top}px 32px 0;">{inner_html}</td></tr>'


def heading(text: str, badge_html: str = "") -> str:
    margin = "16px" if badge_html else "0"
    return row(
        f"{badge_html}"
        f'<h1 class="ink" style="margin:{margin} 0 0;font-size:20px;line-height:1.35;'
        f"font-weight:600;letter-spacing:-0.01em;color:{INK};word-break:break-word;"
        f'">{escape(text)}</h1>',
        top=32,
    )


def para(text: str, top: int = 16, muted: bool = False) -> str:
    size, colour, cls = ("13px", INK3, "ink3") if muted else ("15px", INK2, "ink2")
    return row(
        f'<p class="{cls}" style="margin:0;font-size:{size};line-height:1.6;color:{colour};'
        f'word-break:break-word;">{escape(text)}</p>',
        top=top,
    )


def badge(label: str, tone: Tone) -> str:
    fg, tint = TONES[tone]
    return (
        f'<span class="t-{tone}" style="display:inline-block;background:{tint};color:{fg};'
        "font-size:12px;font-weight:500;line-height:18px;padding:2px 10px 2px 8px;"
        f'border-radius:999px;">{dot(tone, right=6)}{escape(label)}</span>'
    )


def dot(tone: Tone, right: int = 10) -> str:
    fg, _ = TONES[tone]
    return (
        f'<span class="d-{tone}" style="display:inline-block;width:6px;height:6px;'
        f'border-radius:3px;background:{fg};vertical-align:middle;margin:-2px {right}px 0 0;"></span>'
    )


def toned(text: str, tone: Tone) -> str:
    """Text in a status colour, for a value in a table."""
    fg, _ = TONES[tone]
    return f'<span class="c-{tone}" style="color:{fg};font-weight:500;">{escape(text)}</span>'


def label(text: str) -> str:
    return (
        f'<p class="ink3" style="margin:0 0 8px;font-size:13px;font-weight:500;color:{INK3};">'
        f"{escape(text)}</p>"
    )


def section(title: str, inner_html: str, top: int = 28) -> str:
    """A small label over a block (a list, a table)."""
    return row(label(title) + inner_html, top=top)


def buttons(*links: tuple[str, str], top: int = 28) -> str:
    """Link buttons, the first one primary."""
    cells = []
    for i, (text, href) in enumerate(links):
        if i:
            cells.append('<td style="width:8px;font-size:0;line-height:0;">&nbsp;</td>')
        cls, bg, border, colour = (
            ("btn", INK, INK, "#fafafa") if i == 0 else ("btn2", "#ffffff", LINE, INK)
        )
        cells.append(
            f'<td class="{cls}" style="background:{bg};border:1px solid {border};border-radius:6px;">'
            f'<a href="{escape(href, quote=True)}" style="display:inline-block;padding:9px 16px;'
            f"font-size:14px;font-weight:500;line-height:20px;color:{colour};text-decoration:none;"
            f'">{escape(text)}</a></td>'
        )
    return row(
        f'<table role="presentation" cellpadding="0" cellspacing="0"><tr>{"".join(cells)}</tr></table>',
        top=top,
    )


def link_fallback(href: str) -> str:
    """The raw link under a button, for clients that drop buttons."""
    return row(
        f'<p class="ink3" style="margin:0;font-size:13px;line-height:1.6;color:{INK3};">'
        "If the button doesn't work, paste this into your browser:<br>"
        f'<a href="{escape(href, quote=True)}" class="ink2" style="color:{INK2};'
        f'word-break:break-all;">{escape(href)}</a></p>',
        top=16,
    )


def stats(items: Sequence[tuple[str, str]]) -> str:
    """A row of numbers with labels, divided by thin lines."""
    cells = "".join(
        f'<td class="stat line" valign="top" style="width:{100 // len(items)}%;padding:0 12px 12px'
        f" {'0' if i == 0 else '16px'};{'' if i == 0 else f'border-left:1px solid {LINE_SOFT};'}"
        f'">'
        f'<div class="ink3" style="font-size:13px;line-height:1.4;color:{INK3};">{escape(k)}</div>'
        f'<div class="ink" style="margin-top:4px;font-size:22px;line-height:1.2;font-weight:600;'
        f'letter-spacing:-0.01em;color:{INK};">{escape(v)}</div></td>'
        for i, (k, v) in enumerate(items)
    )
    return row(
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>{cells}</tr></table>'
    )


def items(rows_html: Sequence[str]) -> str:
    """A soft box with one line per item; each item is trusted markup."""
    out = "".join(
        f'<tr><td class="ink line" style="padding:9px 14px;'
        f"{f'border-top:1px solid {LINE};' if i else ''}font-size:14px;line-height:1.5;"
        f'color:{INK};word-break:break-word;">{r}</td></tr>'
        for i, r in enumerate(rows_html)
    )
    return (
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="soft" '
        f'style="background:{SOFT};border:1px solid {LINE};border-radius:8px;">{out}</table>'
    )


def table(headers: Sequence[str], rows_html: Sequence[Sequence[str]]) -> str:
    """A plain table: muted header, thin rules; cells are trusted markup.
    Columns after the first are right-aligned (they're numbers)."""

    def align(i: int) -> str:
        return "left" if i == 0 else "right"

    head = "".join(
        f'<th class="ink3 line" align="{align(i)}" style="padding:0 {"0" if i == len(headers) - 1 else "12px"} '
        f"8px 0;border-bottom:1px solid {LINE};font-size:12px;font-weight:500;color:{INK3};"
        f'text-align:{align(i)};">{escape(h)}</th>'
        for i, h in enumerate(headers)
    )
    body = "".join(
        "<tr>"
        + "".join(
            f'<td class="ink line" align="{align(i)}" style="padding:9px {"0" if i == len(r) - 1 else "12px"} '
            f"9px 0;border-bottom:1px solid {LINE_SOFT};font-size:14px;line-height:1.4;color:{INK};"
            f'text-align:{align(i)};{"word-break:break-word;" if i == 0 else "white-space:nowrap;"}">{c}</td>'
            for i, c in enumerate(r)
        )
        + "</tr>"
        for r in rows_html
    )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="font-family:{SANS};"><tr>{head}</tr>{body}</table>'
    )


def notice(text: str, tone: Tone) -> str:
    fg, tint = TONES[tone]
    return row(
        f'<p class="t-{tone}" style="margin:0;padding:10px 14px;background:{tint};color:{fg};'
        f'border-radius:8px;font-size:14px;line-height:1.5;">{escape(text)}</p>'
    )


def page(
    *,
    title: str,
    body_html: str,
    preheader: str = "",
    kicker: str = "",
    footer_html: str = "",
) -> str:
    """The whole email around a card of rows (from the helpers above)."""
    pre = (
        '<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent;">'
        f"{escape(preheader)}{'&#8199;&#65279;&#847;' * 3}</div>"
        if preheader
        else ""
    )
    kick = (
        f'<td align="right" class="ink3" style="font-size:13px;color:{INK3};">{escape(kicker)}</td>'
        if kicker
        else ""
    )
    foot = (
        f'<tr><td class="ink3" style="padding:20px 4px 0;font-size:12px;line-height:1.6;'
        f'color:{INK3};">{footer_html}</td></tr>'
        if footer_html
        else ""
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark"><title>{escape(title)}</title>
<style>{STYLE}</style></head>
<body class="bg" style="margin:0;padding:0;background:{SOFT};-webkit-text-size-adjust:100%;">
{pre}<table role="presentation" width="100%" cellpadding="0" cellspacing="0" class="bg" style="background:{SOFT};">
<tr><td align="center" class="wrap" style="padding:40px 16px;">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" style="width:100%;max-width:600px;font-family:{SANS};">
<tr><td style="padding:0 4px 16px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr>
<td class="ink" style="font-size:15px;font-weight:600;letter-spacing:-0.01em;color:{INK};">{_logo()}<span style="vertical-align:middle;">Sentinel</span></td>{kick}
</tr></table></td></tr>
<tr><td class="card" style="background:#ffffff;border:1px solid {LINE};border-radius:10px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{body_html}<tr><td style="height:32px;font-size:0;line-height:0;">&nbsp;</td></tr></table>
</td></tr>{foot}
</table></td></tr></table>
</body></html>"""


def footer_link(text: str, path: str) -> str:
    """A muted, underlined link to a page of the app, for the footer."""
    return footer_anchor(text, app_url(path))


def footer_anchor(text: str, href: str) -> str:
    """A muted, underlined link for the footer."""
    return (
        f'<a href="{escape(href, quote=True)}" class="ink3" style="color:{INK3};'
        f'text-decoration:underline;">{escape(text)}</a>'
    )
