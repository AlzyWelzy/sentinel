# ruff: noqa: E501 -- the public page is an inline HTML template
"""Status pages: a public page per account showing chosen servers and
checks, their 90-day uptime, any current incidents, the owner's own
announcements (incident updates, planned maintenance) and upcoming one-off
maintenance windows for the servers on the page.

The public view (/public/status/{slug} as JSON, /status/{slug} as HTML) is
unauthenticated, so it shows only what the owner picked: labels, up/down,
uptime percentages and incident summaries; never hostnames, IPs or targets.
"""

import html
import re
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, cast
from urllib.parse import urlparse

import dns.asyncresolver
import dns.exception
from fastapi import APIRouter, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, EmailStr, Field, TypeAdapter, model_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.config import settings
from app.db import ServiceSession
from app.models import (
    AlertRule,
    Check,
    Host,
    Incident,
    MaintenanceWindow,
    StatusPage,
    StatusPageItem,
    StatusPageUpdate,
    StatusSubscriber,
)
from app.routes.ack import simple_page
from app.services import badges, cfsaas, checkresults, ratelimit, subscriptions
from app.services.heartbeats import is_online, last_seen
from app.services.metrics import MetricsUnavailable, query_instant, query_series
from app.tenancy import Tenant, TenantContext
from app.validation import Trimmed

router = APIRouter(prefix="/v1/status-pages")
public = APIRouter()

MAX_PAGES = 10
MAX_ITEMS = 50
DAYS = 90
# Hosts push every 30 s.
PUSH_SECONDS = 30
TXT_PREFIX = "_sentinel"
DOMAIN_RE = re.compile(
    r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$"
)


class ItemIn(BaseModel):
    label: Annotated[str, Trimmed, Field(min_length=1, max_length=100)]
    host_id: uuid.UUID | None = None
    check_id: uuid.UUID | None = None


class PageIn(BaseModel):
    slug: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{2,62}$")
    title: Annotated[str, Trimmed, Field(min_length=1, max_length=100)]
    description: str | None = Field(default=None, max_length=2000)
    show_values: bool = True
    published: bool = True
    allow_subscriptions: bool = Field(
        default=False, description="visitors can subscribe to updates by email"
    )
    items: list[ItemIn] = Field(default_factory=list, max_length=MAX_ITEMS)


class ItemOut(ItemIn):
    id: uuid.UUID


class DomainOut(BaseModel):
    domain: str
    verified: bool
    # Add this TXT record to prove the domain, and point the domain itself
    # (CNAME) at cname.
    txt_name: str
    txt_value: str
    cname: str


class PageOut(BaseModel):
    id: uuid.UUID
    slug: str
    domain: DomainOut | None = None
    title: str
    description: str | None
    show_values: bool
    published: bool
    allow_subscriptions: bool
    subscribers: int = Field(description="confirmed email subscribers")
    subscribers_pending: int = Field(description="waiting to confirm")
    items: list[ItemOut]
    created_at: datetime
    updated_at: datetime


def _app_host() -> str:
    return urlparse(settings.PUBLIC_APP_URL).hostname or "localhost"


def _domain_out(p: StatusPage) -> DomainOut | None:
    if not p.domain or not p.domain_token:
        return None
    return DomainOut(
        domain=p.domain,
        verified=p.domain_verified_at is not None,
        txt_name=f"{TXT_PREFIX}.{p.domain}",
        txt_value=f"sentinel-verify={p.domain_token}",
        cname=settings.STATUS_DOMAIN_TARGET or _app_host(),
    )


async def _page_out(t: TenantContext, p: StatusPage) -> PageOut:
    confirmed, pending = await subscriptions.counts(t.db, p.id)
    items = await t.db.scalars(
        select(StatusPageItem)
        .where(StatusPageItem.page_id == p.id, StatusPageItem.tenant_id == t.tenant_id)
        .order_by(StatusPageItem.position)
    )
    return PageOut(
        id=p.id,
        slug=p.slug,
        title=p.title,
        description=p.description,
        show_values=p.show_values,
        published=p.published,
        allow_subscriptions=p.allow_subscriptions,
        subscribers=confirmed,
        subscribers_pending=pending,
        domain=_domain_out(p),
        items=[
            ItemOut(
                id=i.id,
                label=i.label,
                host_id=i.host_id,
                check_id=i.check_id,
            )
            for i in items
        ],
        created_at=p.created_at,
        updated_at=p.updated_at,
    )


async def _set_items(t: TenantContext, page: StatusPage, items: list[ItemIn]) -> None:
    host_ids = {i.host_id for i in items if i.host_id}
    check_ids = {i.check_id for i in items if i.check_id}
    for i in items:
        if sum(x is not None for x in (i.host_id, i.check_id)) != 1:
            raise HTTPException(status_code=422, detail="each item shows one server or check")
    if host_ids:
        found = set(
            await t.db.scalars(
                select(Host.id).where(Host.id.in_(host_ids), Host.tenant_id == t.tenant_id)
            )
        )
        if found != host_ids:
            raise HTTPException(status_code=422, detail="unknown host in items")
    if check_ids:
        found = set(
            await t.db.scalars(
                select(Check.id).where(Check.id.in_(check_ids), Check.tenant_id == t.tenant_id)
            )
        )
        if found != check_ids:
            raise HTTPException(status_code=422, detail="unknown check in items")
    await t.db.execute(
        delete(StatusPageItem).where(
            StatusPageItem.page_id == page.id, StatusPageItem.tenant_id == t.tenant_id
        )
    )
    for pos, i in enumerate(items):
        t.db.add(
            StatusPageItem(
                tenant_id=t.tenant_id,
                page_id=page.id,
                label=i.label,
                host_id=i.host_id,
                check_id=i.check_id,
                position=pos,
            )
        )
    _cache.pop(page.slug, None)


async def _get(t: TenantContext, page_id: uuid.UUID) -> StatusPage:
    p = await t.db.scalar(
        select(StatusPage).where(StatusPage.id == page_id, StatusPage.tenant_id == t.tenant_id)
    )
    if p is None:
        raise HTTPException(status_code=404, detail="Status page not found")
    return p


async def _slug_free(slug: str, page_id: uuid.UUID | None) -> bool:
    # Slugs are unique across accounts, which RLS can't see: ask the service role.
    async with ServiceSession() as db:
        owner = await db.scalar(select(StatusPage.id).where(StatusPage.slug == slug))
    return owner is None or owner == page_id


@router.get("")
async def list_pages(t: Tenant) -> list[PageOut]:
    rows = await t.db.scalars(
        select(StatusPage)
        .where(StatusPage.tenant_id == t.tenant_id)
        .order_by(StatusPage.created_at)
    )
    return [await _page_out(t, p) for p in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_page(body: PageIn, t: Tenant) -> PageOut:
    count = len(
        list(await t.db.scalars(select(StatusPage.id).where(StatusPage.tenant_id == t.tenant_id)))
    )
    if count >= MAX_PAGES:
        raise HTTPException(status_code=422, detail=f"at most {MAX_PAGES} status pages")
    if not await _slug_free(body.slug, None):
        raise HTTPException(status_code=409, detail="That address is taken")
    page = StatusPage(tenant_id=t.tenant_id, **body.model_dump(exclude={"items"}))
    t.db.add(page)
    try:
        await t.db.flush()
    except IntegrityError:
        raise HTTPException(status_code=409, detail="That address is taken") from None
    await _set_items(t, page, body.items)
    await t.db.flush()
    await t.db.refresh(page)
    return await _page_out(t, page)


@router.get("/{page_id}")
async def get_page(page_id: uuid.UUID, t: Tenant) -> PageOut:
    return await _page_out(t, await _get(t, page_id))


@router.put("/{page_id}")
async def update_page(page_id: uuid.UUID, body: PageIn, t: Tenant) -> PageOut:
    page = await _get(t, page_id)
    if body.slug != page.slug and not await _slug_free(body.slug, page.id):
        raise HTTPException(status_code=409, detail="That address is taken")
    _cache.pop(page.slug, None)
    for field, value in body.model_dump(exclude={"items"}).items():
        setattr(page, field, value)
    page.updated_at = datetime.now(UTC)
    await _set_items(t, page, body.items)
    await t.db.flush()
    return await _page_out(t, page)


@router.delete("/{page_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_page(page_id: uuid.UUID, t: Tenant) -> None:
    page = await _get(t, page_id)
    _cache.pop(page.slug, None)
    await t.db.delete(page)


# ── Announcements ────────────────────────────────────────────────────────────

UpdateKind = Literal["incident", "maintenance", "info"]
UpdateState = Literal[
    "investigating",
    "identified",
    "monitoring",
    "resolved",
    "scheduled",
    "in_progress",
    "completed",
    "posted",
]
STATES: dict[str, set[str]] = {
    "incident": {"investigating", "identified", "monitoring", "resolved"},
    "maintenance": {"scheduled", "in_progress", "completed"},
    "info": {"posted"},
}
CLOSED = {"resolved", "completed"}
MAX_UPDATES = 200


class UpdateIn(BaseModel):
    kind: UpdateKind
    state: UpdateState
    title: Annotated[str, Trimmed, Field(min_length=1, max_length=200)]
    body: str = Field(default="", max_length=5000)
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @model_validator(mode="after")
    def _check(self) -> "UpdateIn":
        if self.state not in STATES[self.kind]:
            raise ValueError(f"{self.kind} updates are {', '.join(sorted(STATES[self.kind]))}")
        if self.kind == "maintenance" and (self.starts_at is None or self.ends_at is None):
            raise ValueError("maintenance needs starts_at and ends_at")
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("ends_at must be after starts_at")
        return self


class UpdateOut(UpdateIn):
    id: uuid.UUID
    created_at: datetime
    updated_at: datetime


def _update_out(u: StatusPageUpdate) -> UpdateOut:
    return UpdateOut(
        id=u.id,
        kind=cast(UpdateKind, u.kind),
        state=cast(UpdateState, u.state),
        title=u.title,
        body=u.body,
        starts_at=u.starts_at,
        ends_at=u.ends_at,
        created_at=u.created_at,
        updated_at=u.updated_at,
    )


async def _get_update(t: TenantContext, page: StatusPage, update_id: uuid.UUID) -> StatusPageUpdate:
    u = await t.db.scalar(
        select(StatusPageUpdate).where(
            StatusPageUpdate.id == update_id,
            StatusPageUpdate.page_id == page.id,
            StatusPageUpdate.tenant_id == t.tenant_id,
        )
    )
    if u is None:
        raise HTTPException(status_code=404, detail="Update not found")
    return u


@router.get("/{page_id}/updates")
async def list_updates(page_id: uuid.UUID, t: Tenant) -> list[UpdateOut]:
    page = await _get(t, page_id)
    rows = await t.db.scalars(
        select(StatusPageUpdate)
        .where(StatusPageUpdate.page_id == page.id, StatusPageUpdate.tenant_id == t.tenant_id)
        .order_by(StatusPageUpdate.created_at.desc())
        .limit(MAX_UPDATES)
    )
    return [_update_out(u) for u in rows]


NotifyParam = Annotated[
    bool, Query(description="email the page's subscribers (on posting, or when the state changes)")
]


@router.post("/{page_id}/updates", status_code=status.HTTP_201_CREATED)
async def create_update(
    page_id: uuid.UUID, body: UpdateIn, t: Tenant, notify: NotifyParam = True
) -> UpdateOut:
    page = await _get(t, page_id)
    u = StatusPageUpdate(tenant_id=t.tenant_id, page_id=page.id, **body.model_dump())
    if notify and page.allow_subscriptions:
        u.notify_at = datetime.now(UTC)
    t.db.add(u)
    _cache.pop(page.slug, None)
    await t.db.flush()
    await t.db.refresh(u)
    return _update_out(u)


@router.put("/{page_id}/updates/{update_id}")
async def edit_update(
    page_id: uuid.UUID, update_id: uuid.UUID, body: UpdateIn, t: Tenant, notify: NotifyParam = True
) -> UpdateOut:
    page = await _get(t, page_id)
    u = await _get_update(t, page, update_id)
    if notify and page.allow_subscriptions and body.state != u.state:
        u.notify_at = datetime.now(UTC)
    for field, value in body.model_dump().items():
        setattr(u, field, value)
    u.updated_at = datetime.now(UTC)
    _cache.pop(page.slug, None)
    await t.db.flush()
    return _update_out(u)


@router.delete("/{page_id}/updates/{update_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_update(page_id: uuid.UUID, update_id: uuid.UUID, t: Tenant) -> None:
    page = await _get(t, page_id)
    await t.db.delete(await _get_update(t, page, update_id))
    _cache.pop(page.slug, None)


class SubscriberOut(BaseModel):
    id: uuid.UUID
    email: str
    confirmed: bool
    created_at: datetime


@router.get("/{page_id}/subscribers")
async def list_subscribers(page_id: uuid.UUID, t: Tenant) -> list[SubscriberOut]:
    page = await _get(t, page_id)
    rows = await t.db.scalars(
        select(StatusSubscriber)
        .where(StatusSubscriber.page_id == page.id, StatusSubscriber.tenant_id == t.tenant_id)
        .order_by(StatusSubscriber.created_at.desc())
        .limit(subscriptions.MAX_SUBSCRIBERS)
    )
    return [
        SubscriberOut(
            id=r.id, email=r.email, confirmed=r.confirmed_at is not None, created_at=r.created_at
        )
        for r in rows
    ]


@router.delete("/{page_id}/subscribers/{subscriber_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_subscriber(page_id: uuid.UUID, subscriber_id: uuid.UUID, t: Tenant) -> None:
    page = await _get(t, page_id)
    await t.db.execute(
        delete(StatusSubscriber).where(
            StatusSubscriber.id == subscriber_id,
            StatusSubscriber.page_id == page.id,
            StatusSubscriber.tenant_id == t.tenant_id,
        )
    )


# ── Public view ──────────────────────────────────────────────────────────────

ItemStatus = Literal["up", "down", "unknown"]


class PublicDay(BaseModel):
    date: str
    uptime: float | None


class PublicItem(BaseModel):
    id: str = Field(description="for badges: ?item=<id>")
    label: str
    status: ItemStatus
    uptime_90d: float | None
    response_ms: float | None
    days: list[PublicDay]


class PublicIncident(BaseModel):
    title: str
    started_at: datetime
    resolved_at: datetime | None


class PublicUpdate(BaseModel):
    kind: str
    state: str
    title: str
    body: str
    starts_at: datetime | None
    ends_at: datetime | None
    updated_at: datetime


class PublicPage(BaseModel):
    title: str
    description: str | None
    status: Literal["operational", "degraded", "outage", "maintenance"]
    items: list[PublicItem]
    incidents: list[PublicIncident]
    updated_at: datetime
    # Open incident updates and maintenance that's coming or under way.
    active: list[PublicUpdate] = []
    # Closed ones from the last 14 days.
    history: list[PublicUpdate] = []
    # The owner lets visitors subscribe to updates by email.
    subscribe: bool = False


CACHE_SECONDS = 30
_cache: dict[str, tuple[float, PublicPage]] = {}


async def _daily(
    tenant_id: uuid.UUID, expr: str, per_second: float | None, since: int | None = None
) -> list[PublicDay]:
    """Uptime per UTC day for the last DAYS days. expr has WINDOW where the
    range goes. per_second set: expr counts pushes, turned into a percentage
    of the pushes expected (per_second of them per second) over the part of
    each day after `since` (when the server was added); otherwise expr is
    already a 0-1 ratio."""
    now = int(time.time())
    today = now // 86400 * 86400
    start = today - (DAYS - 1) * 86400
    points: dict[int, float] = {}
    try:
        # Whole days, each evaluated at its end (the next midnight).
        if DAYS > 1:
            for s_ in await query_series(
                tenant_id, expr.replace("WINDOW", "1d"), start + 86400, today, 86400, []
            ):
                points.update({int(ts) - 86400: v for ts, v in s_["points"]})
        # Today so far.
        elapsed = max(now - today, 60)
        for _, v in await query_instant(tenant_id, expr.replace("WINDOW", f"{elapsed}s")):
            points[today] = v
    except MetricsUnavailable:
        pass
    days = []
    for d in range(DAYS):
        ts = start + d * 86400
        v = points.get(ts)
        if v is not None and per_second:
            observed = min(ts + 86400, now) - max(ts, since or ts)
            v = v / (observed * per_second) if observed >= 60 else None
        days.append(
            PublicDay(
                date=datetime.fromtimestamp(ts, UTC).date().isoformat(),
                uptime=None if v is None else round(min(v * 100, 100.0), 3),
            )
        )
    return days


async def build_public(slug: str) -> PublicPage | None:
    cached = _cache.get(slug)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    async with ServiceSession() as db:
        page = await db.scalar(
            select(StatusPage).where(StatusPage.slug == slug, StatusPage.published)
        )
        if page is None:
            return None
        items = list(
            await db.scalars(
                select(StatusPageItem)
                .where(
                    StatusPageItem.page_id == page.id, StatusPageItem.tenant_id == page.tenant_id
                )
                .order_by(StatusPageItem.position)
            )
        )
        host_ids = [i.host_id for i in items if i.host_id]
        check_ids = [i.check_id for i in items if i.check_id]
        hosts_created = {
            h.id: h.created_at
            for h in await db.scalars(
                select(Host).where(Host.id.in_(host_ids), Host.tenant_id == page.tenant_id)
            )
        }
        checks = {
            c.id: c
            for c in await db.scalars(
                select(Check).where(Check.id.in_(check_ids), Check.tenant_id == page.tenant_id)
            )
        }
        since = datetime.fromtimestamp(time.time() - 7 * 86400, UTC)
        # Only outages belong on a public page: a server that stopped
        # reporting, or an uptime check that's down. Not every alert rule.
        host_down_rules = select(AlertRule.id).where(
            AlertRule.tenant_id == page.tenant_id, AlertRule.kind == "host_down"
        )
        incidents = list(
            await db.scalars(
                select(Incident)
                .where(
                    Incident.tenant_id == page.tenant_id,
                    (
                        Incident.host_id.in_(host_ids)
                        & Incident.check_id.is_(None)
                        & Incident.rule_id.in_(host_down_rules)
                    )
                    | (Incident.check_id.in_(check_ids) & Incident.host_id.is_(None)),
                    (Incident.status == "open") | (Incident.opened_at >= since),
                )
                .order_by(Incident.opened_at.desc())
                .limit(20)
            )
        )
        now = datetime.now(UTC)
        updates = list(
            await db.scalars(
                select(StatusPageUpdate)
                .where(
                    StatusPageUpdate.page_id == page.id,
                    StatusPageUpdate.tenant_id == page.tenant_id,
                    StatusPageUpdate.state.not_in(CLOSED)
                    | (StatusPageUpdate.updated_at >= now - timedelta(days=14)),
                )
                .order_by(StatusPageUpdate.created_at.desc())
                .limit(30)
            )
        )
        # One-off maintenance windows on the page's servers, coming within a
        # week or under way, announce themselves (weekly ones would be noise).
        windows = list(
            await db.scalars(
                select(MaintenanceWindow).where(
                    MaintenanceWindow.tenant_id == page.tenant_id,
                    MaintenanceWindow.enabled,
                    MaintenanceWindow.schedule == "once",
                    MaintenanceWindow.host_id.in_(host_ids),
                    MaintenanceWindow.ends_at > now,
                    MaintenanceWindow.starts_at < now + timedelta(days=7),
                )
            )
        )
    seen = await last_seen(host_ids)
    results = await checkresults.latest(check_ids)
    labels = {i.host_id or i.check_id: i.label for i in items}
    out_items = []
    for i in items:
        if i.host_id:
            st = (
                "up"
                if is_online(seen.get(i.host_id))
                else ("down" if seen.get(i.host_id) else "unknown")
            )
            days = await _daily(
                page.tenant_id,
                f'count_over_time(sentinel_uptime_seconds{{host_id="{i.host_id}"}}[WINDOW])',
                1 / PUSH_SECONDS,
                since=int(hosts_created[i.host_id].timestamp())
                if i.host_id in hosts_created
                else None,
            )
            response = None
        else:
            c = checks.get(i.check_id)  # type: ignore[arg-type]
            if c is None:
                continue
            res = results.get(c.id, [])
            failing = sum(1 for r in res if not r.get("ok"))
            need = min(c.min_failing, len(res)) if c.on_probes else 1
            st = "unknown" if not res else ("down" if failing >= max(need, 1) else "up")
            days = await _daily(
                page.tenant_id,
                f'avg(avg_over_time(sentinel_check_up{{check_id="{c.id}"}}[WINDOW]))',
                None,
            )
            lat = [r["latency_ms"] for r in res if r.get("latency_ms")]
            response = round(sum(lat) / len(lat), 1) if lat and page.show_values else None
        known = [d.uptime for d in days if d.uptime is not None]
        out_items.append(
            PublicItem(
                id=str(i.id),
                label=i.label,
                status=st,
                uptime_90d=round(sum(known) / len(known), 3)
                if known and page.show_values
                else None,
                response_ms=response,
                days=days
                if page.show_values
                else [PublicDay(date=d.date, uptime=None) for d in days],
            )
        )
    labels_by_host = {i.host_id: i.label for i in items if i.host_id}
    active = [
        PublicUpdate(
            kind=u.kind,
            state=u.state,
            title=u.title,
            body=u.body,
            starts_at=u.starts_at,
            ends_at=u.ends_at,
            updated_at=u.updated_at,
        )
        for u in updates
        if u.state not in CLOSED
    ]
    for w in windows:
        if w.starts_at is None or w.ends_at is None:
            continue
        under_way = w.starts_at <= now
        active.append(
            PublicUpdate(
                kind="maintenance",
                state="in_progress" if under_way else "scheduled",
                title=f"Planned maintenance: {labels_by_host.get(w.host_id, 'Service')}",
                body="Some services may be briefly unavailable during this window.",
                starts_at=w.starts_at,
                ends_at=w.ends_at,
                updated_at=w.starts_at,
            )
        )
    history = [
        PublicUpdate(
            kind=u.kind,
            state=u.state,
            title=u.title,
            body=u.body,
            starts_at=u.starts_at,
            ends_at=u.ends_at,
            updated_at=u.updated_at,
        )
        for u in updates
        if u.state in CLOSED
    ]
    down = sum(1 for i in out_items if i.status == "down")
    overall = "operational" if down == 0 else ("outage" if down == len(out_items) else "degraded")
    # The owner's word counts: an open incident announcement means something's wrong.
    if overall == "operational" and any(a.kind == "incident" for a in active):
        overall = "degraded"
    if overall == "operational" and any(
        a.kind == "maintenance" and a.state == "in_progress" for a in active
    ):
        overall = "maintenance"
    result = PublicPage(
        subscribe=page.allow_subscriptions,
        title=page.title,
        description=page.description,
        status=overall,
        items=out_items,
        incidents=[
            PublicIncident(
                # The owner's label, not the internal summary (which names hosts).
                title=f"{labels.get(inc.host_id or inc.check_id, 'Service')}: "
                + ("investigating" if inc.status == "open" else "resolved"),
                started_at=inc.opened_at,
                resolved_at=inc.resolved_at,
            )
            for inc in incidents
        ],
        updated_at=datetime.now(UTC),
        active=active,
        history=history,
    )
    _cache[slug] = (time.monotonic(), result)
    return result


@public.get("/public/status/{slug}", tags=["public"])
async def public_status(slug: str) -> PublicPage:
    page = await build_public(slug)
    if page is None:
        raise HTTPException(status_code=404, detail="Status page not found")
    return page


# Status tones as CSS variables of the page below, so dark mode swaps them.
COLOURS = {"up": "var(--ok)", "down": "var(--bad)", "unknown": "var(--idle)"}
BANNER = {
    "operational": ("var(--ok)", "All systems operational"),
    "degraded": ("var(--warn)", "Some systems are having problems"),
    "outage": ("var(--bad)", "Major outage"),
    "maintenance": ("var(--info)", "Planned maintenance in progress"),
}
STATE_LABEL = {
    "investigating": "Investigating",
    "identified": "Identified",
    "monitoring": "Monitoring",
    "resolved": "Resolved",
    "scheduled": "Scheduled",
    "in_progress": "In progress",
    "completed": "Completed",
    "posted": "Update",
}

# The web app's status page (web/src/app/status/[slug]) for customers' own
# domains, which the API serves itself: same calm look, dark mode included.
STATUS_STYLE = """
:root{color-scheme:light dark;--bg:#fafafa;--panel:#fff;--panel2:#f4f4f5;--line:#e4e4e7;
--ink:#18181b;--ink2:#52525b;--ink3:#696971;--ok:#116b34;--warn:#9a4a06;--bad:#c81e1e;
--info:#1f5bd6;--idle:#a1a1aa}
@media (prefers-color-scheme:dark){:root{--bg:#0a0a0b;--panel:#111113;--panel2:#18181b;
--line:#27272a;--ink:#fafafa;--ink2:#a1a1aa;--ink3:#8a8a93;--ok:#4ade80;--warn:#fbbf24;
--bad:#f87171;--info:#60a5fa;--idle:#71717a}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);-webkit-font-smoothing:antialiased;
font:15px/1.6 Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif}
main{max-width:768px;margin:0 auto;padding:64px 16px 48px}
h1{margin:0;font-size:30px;line-height:1.2;font-weight:600;letter-spacing:-.02em}
h2{margin:32px 0 12px;font-size:16px;font-weight:600}
.lead{margin:8px 0 0;color:var(--ink2)}
.box{background:var(--panel);border:1px solid var(--line);border-radius:8px;
box-shadow:0 1px 2px rgb(0 0 0/.04)}
.banner{display:flex;align-items:center;gap:12px;margin-top:32px;padding:16px 20px;font-weight:500}
.dot{flex:none;width:8px;height:8px;border-radius:50%}.banner .dot{width:10px;height:10px}
.update{margin-top:16px;padding:20px}.update .meta{margin:0;font-size:12px;font-weight:500;color:var(--ink3)}
.update h3{margin:4px 0 0;font-size:15px;font-weight:600}.update p{margin:4px 0 0;font-size:14px;
color:var(--ink2);white-space:pre-wrap}.update small{display:block;margin-top:8px}
.items{margin-top:24px;overflow:hidden}.item{padding:16px}.item+.item{border-top:1px solid var(--line)}
.row{display:flex;align-items:center;justify-content:space-between;gap:12px}
.name{display:flex;align-items:center;gap:8px;font-weight:500;min-width:0;overflow-wrap:anywhere}
.stat{font-size:14px;color:var(--ink2);font-variant-numeric:tabular-nums;white-space:nowrap}
.bars{display:flex;gap:2px;margin-top:12px;height:28px}.bars i{flex:1;border-radius:2px}
ul{list-style:none;margin:0;padding:0}li{margin-top:8px;padding:12px 16px;font-size:14px}
li b{font-weight:500}small{color:var(--ink3);font-size:13px}
.sub{margin-top:32px;padding:20px}.sub h2{margin:0}.sub p{margin:4px 0 16px;font-size:14px;color:var(--ink2)}
.sub form{display:flex;gap:8px;flex-wrap:wrap}.sub input{flex:1;min-width:0;height:36px;padding:0 12px;
font:inherit;font-size:14px;color:var(--ink);background:var(--panel);border:1px solid var(--line);border-radius:6px}
.sub button{height:36px;padding:0 16px;font:inherit;font-size:14px;font-weight:500;color:var(--bg);
background:var(--ink);border:0;border-radius:6px;cursor:pointer}
footer{margin-top:48px;text-align:center;font-size:12px;color:var(--ink3)}
footer a{color:inherit}
@media (max-width:520px){.row{flex-direction:column;align-items:flex-start;gap:4px}}
"""


def _bar(uptime: float | None, day: str = "") -> str:
    if uptime is None:
        colour, label = "var(--panel2)", "no data"
    elif uptime >= 99.9:
        colour, label = "var(--ok)", f"{uptime:.2f}%"
    elif uptime >= 99:
        colour, label = "var(--warn)", f"{uptime:.2f}%"
    else:
        colour, label = "var(--bad)", f"{uptime:.2f}%"
    title = f' title="{html.escape(day)}: {label}"' if day else ""
    return f'<i style="background:{colour}"{title}></i>'


@public.get("/status/{slug}", response_class=HTMLResponse, include_in_schema=False)
async def public_status_html(slug: str) -> HTMLResponse:
    page = await build_public(slug)
    if page is None:
        return HTMLResponse("<h1>Status page not found</h1>", status_code=404)
    e = html.escape
    colour, text = BANNER[page.status]
    rows = []
    for i in page.items:
        bars = "".join(_bar(d.uptime, str(d.date)) for d in i.days)
        stats = []
        if i.uptime_90d is not None:
            stats.append(f"{i.uptime_90d:.2f}% uptime")
        if i.response_ms is not None:
            stats.append(f"{i.response_ms:.0f} ms")
        status = i.status.title() if i.status != "unknown" else "No data"
        rows.append(
            f'<div class="item"><div class="row"><span class="name">'
            f'<span class="dot" style="background:{COLOURS[i.status]}" title="{e(status)}"></span>'
            f"{e(i.label)}</span>"
            f'<span class="stat">{e(" · ".join(stats))}</span></div>'
            f'<div class="bars" aria-label="Daily uptime, last 90 days">{bars}</div></div>'
        )

    def update_html(u: PublicUpdate) -> str:
        when = ""
        if u.starts_at and u.ends_at:
            when = f"<small>{u.starts_at:%d %b %H:%M} – {u.ends_at:%d %b %H:%M} UTC</small>"
        kind = {"incident": "Incident", "maintenance": "Maintenance"}.get(u.kind, "Update")
        return (
            f'<section class="box update"><p class="meta">{kind} · '
            f"{e(STATE_LABEL.get(u.state, u.state))}</p><h3>{e(u.title)}</h3>"
            + (f"<p>{e(u.body)}</p>" if u.body else "")
            + f"{when}<small>Updated {u.updated_at:%d %b %Y %H:%M} UTC</small></section>"
        )

    active = "".join(update_html(u) for u in page.active)
    history = "".join(update_html(u) for u in page.history)
    incidents = (
        "".join(
            f'<li class="box"><b>{e(inc.title)}</b><br><small>{inc.started_at:%d %b %Y %H:%M} UTC'
            + (f" · resolved {inc.resolved_at:%H:%M}" if inc.resolved_at else " · ongoing")
            + "</small></li>"
            for inc in page.incidents
        )
        or '<li class="box"><small>No incidents in the past week.</small></li>'
    )
    description = f'<p class="lead">{e(page.description)}</p>' if page.description else ""
    subscribe = ""
    if page.subscribe:
        action = f"{settings.PUBLIC_API_URL.rstrip('/')}/public/status/{slug}/subscribe"
        subscribe = (
            '<section class="box sub"><h2>Get updates by email</h2>'
            "<p>We'll email you when something is posted here. Unsubscribe any time.</p>"
            f'<form method="post" action="{e(action, quote=True)}">'
            '<input type="email" name="email" required autocomplete="email" '
            'placeholder="you@example.com" aria-label="Email address">'
            '<button type="submit">Subscribe</button></form></section>'
        )
    body = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="60">
<title>{e(page.title)}</title><style>{STATUS_STYLE}</style></head>
<body><main><h1>{e(page.title)}</h1>{description}
<div class="box banner"><span class="dot" style="background:{colour}"></span>{text}</div>{active}
<section class="box items">{"".join(rows)}</section>
<h2>Recent incidents</h2><ul>{incidents}</ul>
{f"<h2>Past updates</h2>{history}" if history else ""}{subscribe}
<footer>Updated {page.updated_at:%d %b %Y %H:%M} UTC · Powered by
<a href="{e(settings.PUBLIC_APP_URL.rstrip("/"))}/source">Sentinel</a></footer></main></body></html>"""
    return HTMLResponse(body, headers={"Cache-Control": f"public, max-age={CACHE_SECONDS}"})


# --- Email subscriptions ---------------------------------------------------

_EMAIL = TypeAdapter(EmailStr)
SUBSCRIBED = (
    "Check your inbox: we sent a link to confirm. Nothing else is sent until you follow it."
)


def _sub_footer(title: str) -> str:
    return f"Status updates for {title}, sent by Sentinel."


@public.post("/public/status/{slug}/subscribe", include_in_schema=False)
async def subscribe(slug: str, request: Request) -> Response:
    """Subscribe an address to a page's updates: JSON {"email": ...} from the
    web page, or a plain form post from the page served on a custom domain.
    The answer is the same whether or not the address was already there."""
    form = "application/json" not in request.headers.get("content-type", "")
    try:
        raw = (await request.form()).get("email") if form else (await request.json()).get("email")
        email = str(_EMAIL.validate_python(str(raw or "").strip()))
    except Exception:
        if form:
            return simple_page(
                "Not an email address",
                "<h1>That isn't an email address</h1><p>Go back and check it.</p>",
                status_code=422,
                footer="Status updates, sent by Sentinel.",
            )
        raise HTTPException(status_code=422, detail="Enter a valid email address") from None
    await ratelimit.hit("status-sub", ratelimit.client_ip(request), 10, 3600)
    await ratelimit.hit("status-sub-email", email.lower(), 3, 86400)
    async with ServiceSession() as db, db.begin():
        page = await db.scalar(
            select(StatusPage).where(
                StatusPage.slug == slug, StatusPage.published, StatusPage.allow_subscriptions
            )
        )
        if page is None:
            raise HTTPException(status_code=404, detail="This page doesn't take subscriptions")
        title = page.title
        await subscriptions.subscribe(db, page, email)
    if form:
        return simple_page(
            "Check your inbox",
            f'<span class="done">Almost there</span><h1>Confirm your email</h1><p>{SUBSCRIBED}</p>',
            footer=_sub_footer(title),
        )
    return JSONResponse({"detail": SUBSCRIBED}, status_code=202)


SUB_INVALID = (
    "Link not valid",
    "<h1>This link isn't valid</h1><p>The subscription may already have been removed.</p>",
)


@public.get("/public/subscriptions/{token}", include_in_schema=False)
async def subscription_page(token: str, action: str | None = None) -> HTMLResponse:
    """Shows a button; only POST changes anything, so mail scanners that
    fetch links don't confirm or unsubscribe anyone."""
    async with ServiceSession() as db:
        found = await subscriptions.find(db, token)
    if found is None:
        return simple_page(*SUB_INVALID, status_code=404, footer="Sent by Sentinel.")
    row, page = found
    t = html.escape(page.title)
    unsub = (
        '<form method="post" action="?action=unsubscribe">'
        '<button class="light" type="submit">Unsubscribe</button></form>'
    )
    if action == "unsubscribe":
        body = (
            f"<h1>Unsubscribe from {t}?</h1><p>You won't get its status updates any more.</p>"
            '<div class="actions"><form method="post" action="?action=unsubscribe">'
            '<button type="submit">Unsubscribe</button></form></div>'
        )
    elif row.confirmed_at is None:
        body = (
            f"<h1>Subscribe to {t}?</h1><p>Confirm to get its status updates at "
            f"{html.escape(row.email)}.</p>"
            '<div class="actions"><form method="post" action="?action=confirm">'
            f'<button type="submit">Confirm subscription</button></form>{unsub}</div>'
        )
    else:
        body = (
            f'<span class="done">Subscribed</span><h1>{t}</h1><p>Updates go to '
            f'{html.escape(row.email)}.</p><div class="actions">{unsub}</div>'
        )
    return simple_page(page.title, body, footer=_sub_footer(page.title))


@public.post("/public/subscriptions/{token}", include_in_schema=False)
async def subscription_action(token: str, action: str = "confirm") -> HTMLResponse:
    async with ServiceSession() as db, db.begin():
        found = await subscriptions.find(db, token)
        if found is None:
            return simple_page(*SUB_INVALID, status_code=404, footer="Sent by Sentinel.")
        row, page = found
        title = page.title
        url = subscriptions.page_url(page)
        if action == "unsubscribe":
            await subscriptions.unsubscribe(db, row)
            body = (
                f'<span class="done">Unsubscribed</span><h1>{html.escape(title)}</h1>'
                "<p>You won't get its status updates any more.</p>"
            )
        else:
            await subscriptions.confirm(db, row)
            body = (
                f'<span class="done">Subscribed</span><h1>{html.escape(title)}</h1>'
                "<p>You'll get an email when its status is updated.</p>"
            )
    body += (
        f'<div class="actions"><a href="{html.escape(url, quote=True)}" '
        'style="color:inherit">Open the status page</a></div>'
    )
    return simple_page(title, body, footer=_sub_footer(title))


# --- The page on the owner's own domain -----------------------------------


class DomainIn(BaseModel):
    domain: str | None = Field(default=None, max_length=253, description="null removes it")


def _clean_domain(raw: str) -> str:
    d = raw.strip().lower().rstrip(".")
    if d.startswith(("http://", "https://")):
        d = urlparse(d).hostname or ""
    if not DOMAIN_RE.match(d):
        raise HTTPException(status_code=422, detail="Enter a domain name, like status.example.com")
    ours = {
        h
        for u in (settings.PUBLIC_APP_URL, settings.PUBLIC_INGEST_URL, settings.PUBLIC_DOWNLOAD_URL)
        if (h := urlparse(u).hostname)
    }
    base = {".".join(h.split(".")[-2:]) for h in ours if "." in h}
    if any(d == h or d.endswith("." + h) for h in ours | base):
        raise HTTPException(status_code=422, detail="That domain is Sentinel's own")
    return d


@router.put("/{page_id}/domain")
async def set_domain(page_id: uuid.UUID, body: DomainIn, t: Tenant) -> PageOut:
    """Set (or clear) the page's own domain. A new domain starts unverified,
    with a fresh token for its TXT record."""
    page = await _get(t, page_id)
    if body.domain is None or not body.domain.strip():
        if page.domain and page.domain_verified_at:
            await cfsaas.remove(page.domain)
        page.domain = page.domain_token = page.domain_verified_at = None
    else:
        d = _clean_domain(body.domain)
        if d != page.domain:
            if page.domain and page.domain_verified_at:
                await cfsaas.remove(page.domain)
            page.domain, page.domain_token = d, secrets.token_hex(16)
            page.domain_verified_at = None
    page.updated_at = datetime.now(UTC)
    await t.db.flush()
    return await _page_out(t, page)


async def txt_records(name: str) -> list[str]:
    """TXT strings at name; empty when there are none or DNS fails."""
    try:
        answer = await dns.asyncresolver.resolve(name, "TXT", lifetime=5)
    except (dns.exception.DNSException, OSError):
        return []
    return [b"".join(r.strings).decode(errors="replace") for r in answer]


@router.post("/{page_id}/domain/verify")
async def verify_domain(page_id: uuid.UUID, t: Tenant) -> PageOut:
    page = await _get(t, page_id)
    info = _domain_out(page)
    if info is None or page.domain is None:
        raise HTTPException(status_code=422, detail="Set a domain first")
    if settings.STATUS_DOMAIN_TARGET and not cfsaas.enabled():
        # Behind a tunnel only Cloudflare can serve the domain; without the
        # API token it would be "verified" yet unreachable.
        raise HTTPException(
            status_code=503, detail="Own domains aren't available on this server yet"
        )
    if info.verified:
        return await _page_out(t, page)
    if info.txt_value not in await txt_records(info.txt_name):
        raise HTTPException(
            status_code=422,
            detail=f"No TXT record {info.txt_value} at {info.txt_name} yet."
            " DNS changes can take a few minutes.",
        )
    async with ServiceSession() as db:
        taken = await db.scalar(
            select(StatusPage.id).where(
                StatusPage.domain == page.domain,
                StatusPage.domain_verified_at.is_not(None),
                StatusPage.id != page.id,
            )
        )
    if taken:
        raise HTTPException(status_code=409, detail="Another status page already uses that domain")
    if why := await cfsaas.add(page.domain):
        raise HTTPException(status_code=502, detail=f"Couldn't set the domain up: {why}")
    page.domain_verified_at = datetime.now(UTC)
    try:
        await t.db.flush()
    except IntegrityError:
        raise HTTPException(
            status_code=409, detail="Another status page already uses that domain"
        ) from None
    return await _page_out(t, page)


async def _slug_for_domain(domain: str) -> str | None:
    d = domain.strip().lower().rstrip(".").split(":")[0]
    if not DOMAIN_RE.match(d):
        return None
    async with ServiceSession() as db:
        return await db.scalar(
            select(StatusPage.slug).where(
                StatusPage.domain == d,
                StatusPage.domain_verified_at.is_not(None),
                StatusPage.published,
            )
        )


@public.get("/public/domain-check", include_in_schema=False)
async def domain_check(domain: str = Query(max_length=253)) -> Response:
    """Caddy's on-demand TLS asks this before getting a certificate: only
    verified domains of published pages get one."""
    if await _slug_for_domain(domain) is None:
        return Response(status_code=404)
    return Response(status_code=200)


@public.get("/public/host/{rest:path}", include_in_schema=False)
async def by_host(
    rest: str,
    item: str | None = None,
    show: Literal["status", "uptime", "response"] = "status",
    label: str | None = Query(default=None, max_length=60),
    style: Literal["flat", "flat-square", "for-the-badge"] = "flat",
    x_status_host: str = Header(default=""),
) -> Response:
    """A page on its own domain: Caddy rewrites every request for a domain
    it doesn't otherwise serve to /public/host/<path> with the domain in
    X-Status-Host."""
    slug = await _slug_for_domain(x_status_host)
    if slug is None:
        return HTMLResponse("<h1>Status page not found</h1>", status_code=404)
    if rest in ("", "index.html"):
        return await public_status_html(slug)
    if rest == "badge.svg":
        return await status_badge(slug, item, show, label, style)
    if rest == "status.json":
        return Response(
            (await public_status(slug)).model_dump_json(), media_type="application/json"
        )
    return HTMLResponse("<h1>Not found</h1>", status_code=404)


# --- Badges -----------------------------------------------------------------

PAGE_BADGE = {
    "operational": ("operational", "green"),
    "degraded": ("degraded", "orange"),
    "outage": ("outage", "red"),
    "maintenance": ("maintenance", "blue"),
}
ITEM_BADGE = {"up": ("up", "green"), "down": ("down", "red"), "unknown": ("no data", "grey")}


def _svg(svg: str, status_code: int = 200) -> Response:
    return Response(
        svg,
        status_code=status_code,
        media_type="image/svg+xml",
        headers={
            "Cache-Control": "public, max-age=60",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
        },
    )


@public.get("/public/status/{slug}/badge.svg", tags=["public"], response_class=Response)
async def status_badge(
    slug: str,
    item: str | None = Query(default=None, description="an item id from the page; none: the page"),
    show: Literal["status", "uptime", "response"] = "status",
    label: str | None = Query(default=None, max_length=60),
    style: Literal["flat", "flat-square", "for-the-badge"] = "flat",
) -> Response:
    """A badge for a published status page or one item on it. Only what the
    page itself shows: uptime and response time need the page's values on."""
    page = await build_public(slug)
    if page is None:
        return _svg(
            badges.render(label or "status", "not found", badges.COLOURS["grey"], style), 404
        )
    if item is None:
        if show != "status":
            return _svg(
                badges.render(label or "status", "pick an item", badges.COLOURS["grey"], style), 422
            )
        value, colour = PAGE_BADGE[page.status]
        return _svg(
            badges.render(
                label if label is not None else page.title, value, badges.COLOURS[colour], style
            )
        )
    it = next((i for i in page.items if i.id == item), None)
    if it is None:
        return _svg(
            badges.render(label or "status", "not found", badges.COLOURS["grey"], style), 404
        )
    name = label if label is not None else it.label
    if show == "status":
        value, colour = ITEM_BADGE[it.status]
        return _svg(badges.render(name, value, badges.COLOURS[colour], style))
    if show == "uptime":
        pct = it.uptime_90d
        text = "hidden" if pct is None else f"{pct:.2f}%".replace(".00%", "%")
        return _svg(
            badges.render(
                name if label is not None else f"{it.label} uptime",
                text,
                badges.uptime_colour(pct),
                style,
            )
        )
    ms = it.response_ms
    return _svg(
        badges.render(
            name if label is not None else f"{it.label} response",
            "hidden" if ms is None else f"{ms:.0f} ms",
            badges.COLOURS["blue"] if ms is not None else badges.COLOURS["grey"],
            style,
        )
    )
