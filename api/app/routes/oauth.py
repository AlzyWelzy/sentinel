"""Sign in with Google or GitHub (services/oauth.py has the flow).

The browser-binding cookie (pg_oauth) is httpOnly and SameSite=Lax, so it
comes back on the provider's top-level redirect to the callback; it's
scoped to /auth/oauth and lasts ten minutes. Starting and completing need
the X-Requested-With header, like every other cookie-reading endpoint.

pg_oauth is kept across flows (two tabs signing in at once), so a value
planted from a sibling subdomain would survive into a flow. That only
binds the start: the callback parks the signed-in user under a fresh
secret it makes there (pg_oauth_done), which nobody else can know, and
completing reads that one.
"""

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Cookie, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.config import settings
from app.routes.auth import (
    CSRF_HEADER,
    SessionOut,
    User,
    _require_csrf_header,
    _signed_in,
)
from app.services import accounts, oauth, ratelimit

router = APIRouter(prefix="/auth", tags=["auth"])

BROWSER_COOKIE = "pg_oauth"
DONE_COOKIE = "pg_oauth_done"


def _cookie_path() -> str:
    return f"{settings.API_ROOT_PATH.rstrip('/')}/auth/oauth"


def _bind_browser(response: Response, existing: str | None) -> str:
    """This browser's secret: kept when it already has one, so two tabs
    signing in at once don't undo each other."""
    browser = existing if existing and 30 <= len(existing) <= 100 else oauth.new_browser_secret()
    response.set_cookie(
        BROWSER_COOKIE,
        browser,
        max_age=oauth.FLOW_TTL,
        path=_cookie_path(),
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite="lax",
    )
    return browser


class ProviderOut(BaseModel):
    id: oauth.ProviderId
    name: str


@router.get("/providers")
async def providers() -> list[ProviderOut]:
    """The sign-in providers this installation has set up (none by default)."""
    return [ProviderOut(id=p.id, name=p.name) for p in oauth.enabled_providers()]


class OAuthStartIn(BaseModel):
    next: str | None = Field(
        default=None, max_length=500, description="a path on this site to open afterwards"
    )


class OAuthStartOut(BaseModel):
    authorize_url: str


@router.post("/oauth/{provider}/start")
async def oauth_start(
    provider: oauth.ProviderId,
    body: OAuthStartIn,
    request: Request,
    response: Response,
    pg_oauth: Annotated[str | None, Cookie()] = None,
) -> OAuthStartOut:
    """Sign in (or sign up) with a provider: open authorize_url in this tab."""
    _require_csrf_header(request.headers.get(CSRF_HEADER))
    p = oauth.require_enabled(provider)
    await ratelimit.hit("oauth-start-ip", ratelimit.client_ip(request), 30, 600)
    browser = _bind_browser(response, pg_oauth)
    return OAuthStartOut(authorize_url=await oauth.start(p, browser, next_path=body.next))


@router.post("/oauth/{provider}/link")
async def oauth_link(
    provider: oauth.ProviderId,
    user: User,
    request: Request,
    response: Response,
    pg_oauth: Annotated[str | None, Cookie()] = None,
) -> OAuthStartOut:
    """Link a provider to your account: open authorize_url in this tab; it
    comes back to the account page."""
    p = oauth.require_enabled(provider)
    await ratelimit.hit("oauth-start-ip", ratelimit.client_ip(request), 30, 600)
    browser = _bind_browser(response, pg_oauth)
    url = await oauth.start(p, browser, link_user=str(user.user_id))
    return OAuthStartOut(authorize_url=url)


@router.get("/oauth/{provider}/callback", include_in_schema=False)
async def oauth_callback(
    provider: str,
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    pg_oauth: Annotated[str | None, Cookie()] = None,
) -> RedirectResponse:
    """Where the provider sends the browser back: always a redirect into
    the web app, with ?error=<code> when it didn't work."""
    intent = "signin"

    def back(error_code: str | None = None) -> RedirectResponse:
        if intent == "link":
            target = oauth.app_url(
                "/settings",
                linked="" if error_code else provider,
                oauth_error=error_code or "",
                provider=provider if error_code else "",
            )
        else:
            target = oauth.app_url(
                "/oauth", error=error_code or "", provider=provider if error_code else ""
            )
        return RedirectResponse(target, status_code=status.HTTP_303_SEE_OTHER)

    if provider not in oauth.PROVIDERS or not oauth.enabled(provider):
        return back("off")
    p = oauth.PROVIDERS[provider]
    try:
        await ratelimit.hit("oauth-callback-ip", ratelimit.client_ip(request), 30, 600)
        try:
            record = await oauth.take_state(p, state, pg_oauth)
        except oauth.OAuthError:
            # Cancelled at the provider, or a stale, replayed or foreign state.
            return back("denied" if error else "state")
        intent = record["intent"]
        if error or not code:
            return back("denied")
        identity = await oauth.exchange(p, code[:2000], record)
        if intent == "link":
            await oauth.link(record["user_id"], identity, request)
            return back()
        user_id, new = await oauth.resolve_user(identity, request)
        # Parked under a secret made now (see the module docstring), with
        # the full time to finish however long the provider took.
        finish = oauth.new_browser_secret()
        await oauth.park(finish, user_id, record.get("next"), new)
        done = back()
        done.set_cookie(
            DONE_COOKIE,
            finish,
            max_age=oauth.FLOW_TTL,
            path=_cookie_path(),
            httponly=True,
            secure=settings.COOKIE_SECURE,
            samesite="lax",
        )
        return done
    except oauth.OAuthError as exc:
        return back(exc.code)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
            return back("rate_limited")
        raise


class OAuthCompleteIn(BaseModel):
    totp_code: str | None = Field(default=None, max_length=12)


class OAuthSessionOut(SessionOut):
    next: str = Field(description="the path to open now")


@router.post("/oauth/complete")
async def oauth_complete(
    body: OAuthCompleteIn,
    request: Request,
    response: Response,
    pg_oauth_done: Annotated[str | None, Cookie()] = None,
) -> OAuthSessionOut:
    """Finish signing in with a provider in the browser it came back to;
    401 totp_required asks for the two-factor code."""
    _require_csrf_header(request.headers.get(CSRF_HEADER))
    ip = ratelimit.client_ip(request)
    await ratelimit.hit("oauth-complete-ip", ip, 30, 600)
    s, next_path = await oauth.complete(
        pg_oauth_done, body.totp_code, ip, request.headers.get("user-agent")
    )
    for name in (BROWSER_COOKIE, DONE_COOKIE):
        response.delete_cookie(
            name, path=_cookie_path(), secure=settings.COOKIE_SECURE, httponly=True
        )
    session = _signed_in(response, s)
    return OAuthSessionOut(**session.model_dump(), next=next_path)


class IdentityOut(BaseModel):
    provider: oauth.ProviderId
    email: str | None
    created_at: datetime
    last_used_at: datetime | None


@router.get("/identities")
async def identities(user: User) -> list[IdentityOut]:
    """The providers you can sign in with."""
    return [IdentityOut(**r) for r in await oauth.identities(str(user.user_id))]


@router.delete("/identities/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def unlink_identity(provider: oauth.ProviderId, user: User, request: Request) -> None:
    """Refused (409) when it's your only way to sign in."""
    await oauth.unlink(str(user.user_id), provider, request)


@router.post("/password/set-link", status_code=status.HTTP_202_ACCEPTED)
async def password_set_link(user: User) -> None:
    """Email yourself a link to set (or reset) your password: how an
    account made with a provider gets one."""
    await ratelimit.hit("set-link", str(user.user_id), 3, 3600)
    me = await accounts.get_user(str(user.user_id))
    await accounts.request_password_reset(me["email"])
