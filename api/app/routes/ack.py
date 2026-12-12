"""One-click acknowledge or snooze from an alert, no login needed.

Alerts carry /v1/ack/<incident id>.<signature>; the signature is an HMAC of
the incident id with ACK_SIGNING_SECRET, made by the alerter (alerter/ack.go).
GET shows the incident and buttons; only POST changes anything, so link
previewers and mail scanners that fetch the URL change nothing. Snoozing
holds escalations and reminders for 1 hour, 4 hours, or until the incident
resolves (at most a week).
"""

import base64
import hashlib
import hmac
import html
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import service_session
from app.models import Incident, IncidentEvent
from app.services import audit

router = APIRouter(prefix="/v1/ack", include_in_schema=False)


def ack_token(incident_id: str, secret: str) -> str:
    mac = hmac.new(secret.encode(), f"ack:{incident_id}".encode(), hashlib.sha256).digest()
    return f"{incident_id}.{base64.urlsafe_b64encode(mac[:18]).decode().rstrip('=')}"


def _incident_id(token: str) -> uuid.UUID | None:
    if not settings.ACK_SIGNING_SECRET:
        return None
    incident_id, _, _ = token.partition(".")
    try:
        parsed = uuid.UUID(incident_id)
    except ValueError:
        return None
    if not hmac.compare_digest(token, ack_token(str(parsed), settings.ACK_SIGNING_SECRET)):
        return None
    return parsed


# The calm look of the web app (DESIGN.md), dark mode included: these pages
# open from an email, often on a phone, without the app's own stylesheet.
STYLE = (
    ":root{color-scheme:light dark;--bg:#fafafa;--panel:#fff;--line:#e4e4e7;--ink:#18181b;"
    "--ink2:#52525b;--ink3:#696971;--btn:#18181b;--btn-ink:#fafafa;--ok:#116b34}"
    "@media (prefers-color-scheme:dark){:root{--bg:#0a0a0b;--panel:#111113;--line:#27272a;"
    "--ink:#fafafa;--ink2:#a1a1aa;--ink3:#8a8a93;--btn:#fafafa;--btn-ink:#09090b;--ok:#4ade80}}"
    "*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);"
    "font:15px/1.6 Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;"
    "-webkit-font-smoothing:antialiased}main{max-width:30rem;margin:0 auto;padding:12vh 16px 48px}"
    ".brand{display:flex;align-items:center;gap:8px;margin:0 0 16px 4px;font-weight:600;"
    "letter-spacing:-.01em}.brand img{width:22px;height:22px}"
    ".card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:28px}"
    "h1{margin:0;font-size:20px;line-height:1.35;font-weight:600;letter-spacing:-.01em;"
    "overflow-wrap:anywhere}p{margin:8px 0 0;color:var(--ink2)}"
    ".done{display:inline-flex;align-items:center;gap:6px;margin-bottom:14px;font-size:13px;"
    "font-weight:500;color:var(--ok)}.done:before{content:'';width:6px;height:6px;"
    "border-radius:50%;background:currentColor}"
    ".actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:24px}form{margin:0}"
    "button{font:inherit;font-size:14px;font-weight:500;height:36px;padding:0 14px;"
    "border-radius:6px;border:1px solid var(--btn);background:var(--btn);color:var(--btn-ink);"
    "cursor:pointer}button:active{transform:scale(.98)}"
    "button.light{background:var(--panel);color:var(--ink);border-color:var(--line)}"
    "button.light:hover{background:var(--bg)}"
    "footer{margin:16px 4px 0;font-size:12px;color:var(--ink3)}"
)
ACTOR = "alert email link"
# Snooze choices on the page: path value → (minutes, label).
SNOOZES = {
    "60": (60, "1 hour"),
    "240": (240, "4 hours"),
    "resolved": (7 * 24 * 60, "until resolved"),
}


def _buttons(acknowledged: bool) -> str:
    out = (
        ""
        if acknowledged
        else '<form method="post"><button type="submit">Acknowledge</button></form>'
    )
    for key, (_, label) in SNOOZES.items():
        out += (
            f'<form method="post" action="?snooze={key}">'
            f'<button class="light" type="submit">Snooze {label}</button></form>'
        )
    return f'<div class="actions">{out}</div>'


def _logo() -> str:
    if not settings.PUBLIC_APP_URL:
        return ""
    src = html.escape(f"{settings.PUBLIC_APP_URL.rstrip('/')}/icons/icon-192.png", quote=True)
    return f'<img src="{src}" alt="">'


def simple_page(
    title: str,
    body: str,
    status_code: int = 200,
    footer: str = "From a Sentinel alert email. Open the dashboard to see the whole incident.",
) -> HTMLResponse:
    """A small page in the app's look, for links in emails."""
    return HTMLResponse(
        status_code=status_code,
        headers={
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex",
            "Referrer-Policy": "no-referrer",
        },
        content=f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{html.escape(title)} · Sentinel</title>
<style>{STYLE}</style></head><body><main>
<div class="brand">{_logo()}Sentinel</div><div class="card">{body}</div>
<footer>{html.escape(footer)}</footer>
</main></body></html>""",
    )


async def _load(token: str, db: AsyncSession) -> Incident | None:
    incident_id = _incident_id(token)
    if incident_id is None:
        return None
    return await db.scalar(select(Incident).where(Incident.id == incident_id))


INVALID = (
    "Link not valid",
    "<h1>This link isn't valid</h1><p>Open the alert from your dashboard instead.</p>",
)


@router.get("/{token}")
async def show(
    token: str, db: AsyncSession = Depends(service_session, scope="function")
) -> HTMLResponse:
    incident = await _load(token, db)
    if incident is None:
        return simple_page(*INVALID, status_code=404)
    summary = html.escape(incident.summary)
    if incident.status != "open":
        return simple_page("Resolved", f"<h1>{summary}</h1><p>This alert has already resolved.</p>")
    snoozed = incident.snoozed_until and incident.snoozed_until > datetime.now(UTC)
    note = f" Snoozed until {incident.snoozed_until:%Y-%m-%d %H:%M} UTC." if snoozed else ""
    if incident.acknowledged_at is not None:
        who = html.escape(incident.acknowledged_by or "someone")
        return simple_page(
            "Acknowledged",
            f"<h1>{summary}</h1><p>Already acknowledged by {who}.{note}</p>{_buttons(True)}",
        )
    return simple_page(
        "Acknowledge alert",
        f"<h1>{summary}</h1><p>Opened {incident.opened_at:%Y-%m-%d %H:%M} UTC on "
        f"{html.escape(incident.hostname)}. Acknowledging stops further escalation; snoozing "
        f"holds it for a while.{note}</p>{_buttons(False)}",
    )


@router.post("/{token}")
async def acknowledge(
    token: str,
    request: Request,
    snooze: str | None = None,
    db: AsyncSession = Depends(service_session, scope="function"),
) -> HTMLResponse:
    incident = await _load(token, db)
    if incident is None:
        return simple_page(*INVALID, status_code=404)
    summary = html.escape(incident.summary)
    if incident.status != "open":
        return simple_page("Resolved", f"<h1>{summary}</h1><p>This alert has already resolved.</p>")
    if snooze is not None:
        if snooze not in SNOOZES:
            return simple_page(*INVALID, status_code=404)
        minutes, label = SNOOZES[snooze]
        incident.snoozed_until = datetime.now(UTC) + timedelta(minutes=minutes)
        incident.snoozed_by = ACTOR
        message = f"Snoozed {label} from the link in an alert"
        db.add(
            IncidentEvent(
                tenant_id=incident.tenant_id,
                incident_id=incident.id,
                kind="snoozed",
                message=message,
                actor=ACTOR,
            )
        )
        await audit.record(
            db,
            tenant_id=incident.tenant_id,
            actor=ACTOR,
            actor_kind="system",
            action="incident.snooze",
            summary=f"Snoozed an incident {label} from an alert email",
            target_id=str(incident.id),
            request=request,
        )
        return simple_page(
            "Snoozed",
            f'<span class="done">Snoozed</span><h1>{summary}</h1><p>Snoozed {label}: '
            "no escalations or reminders until "
            f"{incident.snoozed_until:%Y-%m-%d %H:%M} UTC, or until it resolves.</p>",
        )
    if incident.acknowledged_at is None:
        incident.acknowledged_at = datetime.now(UTC)
        incident.acknowledged_by = ACTOR
        db.add(
            IncidentEvent(
                tenant_id=incident.tenant_id,
                incident_id=incident.id,
                kind="acknowledged",
                message="Acknowledged from the link in an alert: escalation stopped",
                actor=ACTOR,
            )
        )
        await audit.record(
            db,
            tenant_id=incident.tenant_id,
            actor=ACTOR,
            actor_kind="system",
            action="incident.acknowledge",
            summary="Acknowledged an incident from an alert email",
            target_id=str(incident.id),
            request=request,
        )
    return simple_page(
        "Acknowledged",
        f'<span class="done">Acknowledged</span><h1>{summary}</h1>'
        "<p>No further escalation will be sent.</p>",
    )
