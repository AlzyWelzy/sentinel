"""Status page subscriptions: visitors get a page's updates by email.

A visitor gives an address on the public page (when the owner turned
subscriptions on). Nothing but a confirmation email goes to it until its
link is followed (double opt-in), so the form can't be used to mail
strangers. The link's token is the subscriber's id signed with AUTH_SECRET
(so nothing secret is stored and old emails' links keep working); it also
unsubscribes, and every update email carries it.

Updates are mailed by the jobs worker (`send_pending`), not the request
that posts them: status_page_updates.notify_at marks an update to send,
set when it's posted or its state changes. The emails go through
account_emails, so the alerter's SMTP sender and retries deliver them.
"""

import base64
import hashlib
import hmac
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import StatusPage, StatusPageUpdate, StatusSubscriber
from app.services import account_emails
from app.services import email_layout as layout

# Updates mailed per run of the jobs loop, and subscribers per page: a page
# with more than this many is mailed in later runs (notify_at stays set).
BATCH = 20
MAX_SUBSCRIBERS = 5000

KIND_LABEL = {"incident": "Incident", "maintenance": "Maintenance", "info": "Update"}
STATE_LABEL = {
    "investigating": "Investigating",
    "identified": "Identified",
    "monitoring": "Monitoring",
    "resolved": "Resolved",
    "scheduled": "Scheduled",
    "in_progress": "In progress",
    "completed": "Completed",
    "posted": "Posted",
}
CLOSED = {"resolved", "completed"}


def _mac(secret: str, sub_id: str) -> str:
    mac = hmac.new(secret.encode(), f"status-sub:{sub_id}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac[:18]).decode().rstrip("=")


def token_for(sub_id: uuid.UUID) -> str:
    return f"{sub_id}.{_mac(settings.AUTH_SECRET, str(sub_id))}"


def subscriber_id(token: str) -> uuid.UUID | None:
    """The id a token was made for, if its signature holds (with the
    current or the previous AUTH_SECRET)."""
    raw, _, mac = token.partition(".")
    try:
        sub_id = uuid.UUID(raw)
    except ValueError:
        return None
    for secret in (settings.AUTH_SECRET, settings.AUTH_SECRET_PREVIOUS):
        if secret and hmac.compare_digest(mac, _mac(secret, str(sub_id))):
            return sub_id
    return None


def manage_link(token: str, action: str = "") -> str:
    base = f"{settings.PUBLIC_API_URL.rstrip('/')}/public/subscriptions/{token}"
    return f"{base}?action={action}" if action else base


def page_url(page: StatusPage) -> str:
    if page.domain and page.domain_verified_at:
        return f"https://{page.domain}"
    return f"{settings.PUBLIC_APP_URL.rstrip('/')}/status/{page.slug}"


@dataclass
class Subscribed:
    """What a subscribe request did, for tests and logs; the visitor is told
    the same thing either way, so the form doesn't reveal who subscribed."""

    queued_confirmation: bool


async def subscribe(db: AsyncSession, page: StatusPage, email: str) -> Subscribed:
    """Add (or re-confirm) an address. Runs in a service session."""
    email = email.strip()
    row = await db.scalar(
        select(StatusSubscriber).where(
            StatusSubscriber.page_id == page.id,
            func.lower(StatusSubscriber.email) == email.lower(),
        )
    )
    if row is not None and row.confirmed_at is not None:
        return Subscribed(queued_confirmation=False)
    if row is None:
        count = await db.scalar(
            select(func.count())
            .select_from(StatusSubscriber)
            .where(StatusSubscriber.page_id == page.id)
        )
        if (count or 0) >= MAX_SUBSCRIBERS:
            return Subscribed(queued_confirmation=False)
        row = StatusSubscriber(
            id=uuid.uuid4(), tenant_id=page.tenant_id, page_id=page.id, email=email
        )
        db.add(row)
    token = token_for(row.id)
    txt, htm = _confirm_email(page, token)
    await account_emails.queue(
        db, email, "status_subscribe", f"Confirm your subscription to {page.title}", txt, htm
    )
    return Subscribed(queued_confirmation=True)


async def find(db: AsyncSession, token: str) -> tuple[StatusSubscriber, StatusPage] | None:
    sub_id = subscriber_id(token)
    row = await db.get(StatusSubscriber, sub_id) if sub_id else None
    if row is None:
        return None
    page = await db.get(StatusPage, row.page_id)
    return (row, page) if page is not None else None


async def confirm(db: AsyncSession, row: StatusSubscriber) -> None:
    if row.confirmed_at is None:
        row.confirmed_at = datetime.now(UTC)


async def unsubscribe(db: AsyncSession, row: StatusSubscriber) -> None:
    await db.execute(delete(StatusSubscriber).where(StatusSubscriber.id == row.id))


def _confirm_email(page: StatusPage, token: str) -> tuple[str, str]:
    link = manage_link(token, "confirm")
    title = f"Confirm your subscription to {page.title}"
    lead = (
        f"Someone, hopefully you, asked to get {page.title}'s status updates at this "
        "address. Confirm to start receiving them."
    )
    ignore = "If it wasn't you, ignore this email: nothing more will be sent."
    txt = "\n".join([title, "", lead, "", f"Confirm: {link}", "", ignore])
    body = (
        layout.heading(title)
        + layout.para(lead, top=12)
        + layout.buttons(("Confirm subscription", link))
        + layout.link_fallback(link)
        + layout.para(ignore)
    )
    htm = layout.page(
        title=title,
        preheader=lead,
        kicker=page.title,
        body_html=body,
        footer_html=f"Sent by Sentinel for {layout.escape(page.title)}'s status page.",
    )
    return txt, htm


def update_email(page: StatusPage, u: StatusPageUpdate, token: str) -> tuple[str, str, str]:
    """Subject, text and HTML of one update for one subscriber."""
    kind = KIND_LABEL.get(u.kind, "Update")
    state = STATE_LABEL.get(u.state, u.state)
    if u.state in CLOSED:
        tone: layout.Tone = "ok"
    elif u.kind == "incident":
        tone = "bad"
    elif u.kind == "maintenance":
        tone = "info"
    else:
        tone = "idle"
    when = ""
    if u.starts_at and u.ends_at:
        when = f"{u.starts_at:%d %b %H:%M} – {u.ends_at:%d %b %H:%M} UTC"
    elif u.starts_at:
        when = f"From {u.starts_at:%d %b %Y %H:%M} UTC"
    url = page_url(page)
    stop = manage_link(token, "unsubscribe")
    subject = f"[{page.title}] {u.title}: {state.lower()}"
    lines = [f"{kind} · {state}", u.title, ""]
    if u.body:
        lines += [u.body, ""]
    if when:
        lines += [when, ""]
    lines += [f"Status page: {url}", "", f"Unsubscribe: {stop}"]
    body = layout.heading(u.title, layout.badge(f"{kind} · {state}", tone))
    for i, p in enumerate(x for x in (u.body or "").split("\n\n") if x.strip()):
        body += layout.para(p.strip(), top=12 if i == 0 else 12)
    if when:
        body += layout.para(when, top=12, muted=True)
    body += layout.buttons(("View status page", url))
    htm = layout.page(
        title=subject,
        preheader=(u.body or f"{kind}: {state}")[:140],
        kicker=page.title,
        body_html=body,
        footer_html=(
            f"You get this because you subscribed to {layout.escape(page.title)}'s status "
            f"updates. {layout.footer_anchor('Unsubscribe', stop)}."
        ),
    )
    return subject, "\n".join(lines), htm


async def send_pending(db: AsyncSession) -> int:
    """Mail updates marked to send to their pages' confirmed subscribers, in
    the jobs worker's service session. Returns the number of emails queued."""
    updates = list(
        await db.scalars(
            select(StatusPageUpdate)
            .where(StatusPageUpdate.notify_at.is_not(None))
            .order_by(StatusPageUpdate.notify_at)
            .limit(BATCH)
            .with_for_update(skip_locked=True)
        )
    )
    queued = 0
    for u in updates:
        page = await db.get(StatusPage, u.page_id)
        u.notify_at = None
        if page is None or not page.allow_subscriptions or not page.published:
            continue
        subs = await db.scalars(
            select(StatusSubscriber)
            .where(StatusSubscriber.page_id == page.id, StatusSubscriber.confirmed_at.is_not(None))
            .order_by(StatusSubscriber.created_at)
            .limit(MAX_SUBSCRIBERS)
        )
        for s in subs:
            subject, txt, htm = update_email(page, u, token_for(s.id))
            await account_emails.queue(db, s.email, "status_update", subject, txt, htm)
            queued += 1
    return queued


async def counts(db: AsyncSession, page_id: uuid.UUID) -> tuple[int, int]:
    """(confirmed, waiting for confirmation) for the owner's view."""
    row = (
        await db.execute(
            text(
                "SELECT count(*) FILTER (WHERE confirmed_at IS NOT NULL), "
                "count(*) FILTER (WHERE confirmed_at IS NULL) "
                "FROM status_subscribers WHERE page_id = :p"
            ),
            {"p": page_id},
        )
    ).one()
    return int(row[0]), int(row[1])
