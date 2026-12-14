"""Sign in with Google or GitHub: the OAuth 2.0 authorization code flow
with PKCE. A provider is on when the installation sets its client id and
secret; nothing else changes for anyone who doesn't.

1. Start (routes/oauth.py): a random state, PKCE verifier and nonce go
   into Redis for ten minutes, bound to this browser by a random httpOnly
   cookie of which only the hash is stored. The web app is sent to the
   provider's authorize URL.
2. Callback: the state is taken from Redis once (GETDEL), the browser's
   cookie must match it, and the code is exchanged with the verifier.
   - Google (OpenID Connect): the ID token comes straight from Google's
     token endpoint over TLS, so its signature needn't be checked (OIDC
     Core 3.1.3.7); its issuer, audience, expiry and nonce are, and
     email_verified must be true.
   - GitHub: /user, and the primary address from /user/emails, which must
     be verified.
3. Sign-in: the user is the one the identity is linked to; else the user
   with that address, linked only when that account's address is verified
   (someone could have signed up with another person's address and a
   password of their own); else a new account, verified, without a
   password. The result is parked in Redis under the browser's cookie and
   the browser lands on the web app's /oauth page, which completes it
   (with the two-factor code when the account has one) and gets a session
   like any sign-in.
   Linking from the account page: the identity joins the signed-in user
   who started the flow, and the browser goes back to /settings.
"""

import base64
import hashlib
import json
import logging
import secrets
import time
import uuid
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException, Request, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import native
from app.config import settings
from app.db import ServiceSession
from app.services import account_emails, accounts, audit, ratelimit
from app.services.heartbeats import redis

log = logging.getLogger(__name__)

ProviderId = Literal["google", "github"]
FLOW_TTL = 600  # seconds from start to callback, and from callback to completing
MAX_CODE_TRIES = 5
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
GITHUB_API = "https://api.github.com"

# Tests swap in an httpx.MockTransport; None is the real network.
transport: httpx.AsyncBaseTransport | None = None


@dataclass(frozen=True)
class Provider:
    id: ProviderId
    name: str
    authorize_url: str
    token_url: str
    scope: str


PROVIDERS: dict[str, Provider] = {
    "google": Provider(
        "google",
        "Google",
        "https://accounts.google.com/o/oauth2/v2/auth",
        "https://oauth2.googleapis.com/token",
        "openid email profile",
    ),
    "github": Provider(
        "github",
        "GitHub",
        "https://github.com/login/oauth/authorize",
        "https://github.com/login/oauth/access_token",
        "read:user user:email",
    ),
}


@dataclass(frozen=True)
class Identity:
    provider: str
    subject: str
    email: str
    name: str | None


class OAuthError(Exception):
    """Ends a flow; the browser is sent back with this code, which the web
    app turns into a sentence (web/src/lib/oauth.ts)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _credentials(provider: str) -> tuple[str, str]:
    if provider == "google":
        return settings.GOOGLE_CLIENT_ID, settings.GOOGLE_CLIENT_SECRET
    if provider == "github":
        return settings.GITHUB_CLIENT_ID, settings.GITHUB_CLIENT_SECRET
    return "", ""


def enabled(provider: str) -> bool:
    return provider in PROVIDERS and all(_credentials(provider))


def enabled_providers() -> list[Provider]:
    return [p for p in PROVIDERS.values() if enabled(p.id)]


def require_enabled(provider: str) -> Provider:
    if not enabled(provider):
        raise HTTPException(status_code=404, detail="That sign-in provider isn't set up here")
    return PROVIDERS[provider]


def redirect_uri(provider: str) -> str:
    """The browser reaches the API under /api on the app's origin (Caddy,
    or the web app's dev proxy): the URI to register with the provider."""
    return f"{settings.PUBLIC_APP_URL.rstrip('/')}/api/auth/oauth/{provider}/callback"


def app_url(path: str, **query: str) -> str:
    q = urlencode({k: v for k, v in query.items() if v})
    return f"{settings.PUBLIC_APP_URL.rstrip('/')}{path}{'?' + q if q else ''}"


def safe_next(path: str | None) -> str | None:
    """Only a path on this site: never another origin (//evil, /\\evil).
    Browsers drop tabs and newlines from URLs, so /<tab>/evil is //evil:
    no control characters at all."""
    if (
        not path
        or not path.startswith("/")
        or path.startswith("//")
        or "\\" in path
        or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in path)
    ):
        return None
    return path[:500]


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _state_key(state: str) -> str:
    return f"pg:oauth:state:{native.hash_token(state)}"


def _done_key(browser: str) -> str:
    return f"pg:oauth:done:{native.hash_token(browser)}"


def _tries_key(browser: str) -> str:
    return f"pg:oauth:tries:{native.hash_token(browser)}"


def new_browser_secret() -> str:
    return native.new_opaque_token()


# ── 1. Start ─────────────────────────────────────────────────────────────────


async def start(
    provider: Provider,
    browser: str,
    *,
    next_path: str | None = None,
    link_user: str | None = None,
) -> str:
    """Remembers the flow for this browser; returns the authorize URL."""
    state = native.new_opaque_token()
    verifier = native.new_opaque_token() + native.new_opaque_token()  # 86 characters
    nonce = native.new_opaque_token()
    record = {
        "provider": provider.id,
        "browser": native.hash_token(browser),
        "verifier": verifier,
        "nonce": nonce,
        "intent": "link" if link_user else "signin",
        "user_id": link_user,
        "next": safe_next(next_path),
    }
    await redis.set(_state_key(state), json.dumps(record), ex=FLOW_TTL)
    params = {
        "response_type": "code",
        "client_id": _credentials(provider.id)[0],
        "redirect_uri": redirect_uri(provider.id),
        "scope": provider.scope,
        "state": state,
        "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
        "code_challenge_method": "S256",
    }
    if provider.id == "google":
        params |= {"nonce": nonce, "prompt": "select_account"}
    else:
        params |= {"allow_signup": "true"}
    return f"{provider.authorize_url}?{urlencode(params)}"


# ── 2. Callback ──────────────────────────────────────────────────────────────


async def take_state(provider: Provider, state: str | None, browser: str | None) -> dict:
    """The flow this callback belongs to, once, and only in the browser
    that started it."""
    if not state or not browser or len(state) > 200:
        raise OAuthError("state")
    raw = await redis.getdel(_state_key(state))
    if raw is None:
        raise OAuthError("state")
    record = json.loads(raw)
    if record["provider"] != provider.id or not secrets.compare_digest(
        record["browser"], native.hash_token(browser)
    ):
        raise OAuthError("state")
    return record


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=10, transport=transport, follow_redirects=False)


async def exchange(provider: Provider, code: str, record: dict) -> Identity:
    """Trades the code for who the person is at the provider."""
    client_id, client_secret = _credentials(provider.id)
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(provider.id),
        "client_id": client_id,
        "client_secret": client_secret,
        "code_verifier": record["verifier"],
    }
    try:
        async with _client() as client:
            r = await client.post(
                provider.token_url, data=form, headers={"Accept": "application/json"}
            )
            tokens = r.json() if r.content else {}
            if r.status_code != 200 or not isinstance(tokens, dict) or "error" in tokens:
                log.warning(
                    "%s refused the code: %s %s",
                    provider.name,
                    r.status_code,
                    tokens.get("error") if isinstance(tokens, dict) else "",
                )
                raise OAuthError("provider")
            if provider.id == "google":
                return _google_identity(tokens, record["nonce"], client_id)
            return await _github_identity(client, str(tokens.get("access_token") or ""))
    except httpx.HTTPError as exc:
        log.warning("%s unreachable: %s", provider.name, exc)
        raise OAuthError("provider") from None
    except ValueError:  # not JSON
        raise OAuthError("provider") from None


def _jwt_claims(token: str) -> dict:
    try:
        payload = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        raise OAuthError("provider") from None
    if not isinstance(claims, dict):
        raise OAuthError("provider")
    return claims


def _google_identity(tokens: dict, nonce: str, client_id: str) -> Identity:
    id_token = tokens.get("id_token")
    if not isinstance(id_token, str):
        raise OAuthError("provider")
    c = _jwt_claims(id_token)
    aud = c.get("aud")
    audiences = aud if isinstance(aud, list) else [aud]
    if (
        c.get("iss") not in GOOGLE_ISSUERS
        or client_id not in audiences
        or not isinstance(c.get("exp"), int | float)
        or c["exp"] < time.time() - 60
        or not secrets.compare_digest(str(c.get("nonce", "")), nonce)
        or not c.get("sub")
    ):
        log.warning("Google ID token failed its checks")
        raise OAuthError("provider")
    email = str(c.get("email") or "").strip().lower()
    if not email or c.get("email_verified") not in (True, "true"):
        raise OAuthError("email_unverified")
    return Identity("google", str(c["sub"]), email, (c.get("name") or None))


async def _github_identity(client: httpx.AsyncClient, access_token: str) -> Identity:
    if not access_token:
        raise OAuthError("provider")
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    user = await client.get(f"{GITHUB_API}/user", headers=headers)
    emails = await client.get(f"{GITHUB_API}/user/emails", headers=headers)
    if user.status_code != 200 or emails.status_code != 200:
        log.warning("GitHub user lookup failed: %s %s", user.status_code, emails.status_code)
        raise OAuthError("provider")
    profile, addresses = user.json(), emails.json()
    if not isinstance(profile, dict) or not profile.get("id") or not isinstance(addresses, list):
        raise OAuthError("provider")
    primary = next(
        (
            e
            for e in addresses
            if isinstance(e, dict) and e.get("primary") and e.get("verified") and e.get("email")
        ),
        None,
    )
    if primary is None:
        raise OAuthError("email_unverified")
    name = profile.get("name") or profile.get("login") or None
    return Identity("github", str(profile["id"]), str(primary["email"]).strip().lower(), name)


# ── 3. Signing in or linking ─────────────────────────────────────────────────


async def _tell_owner(db: AsyncSession, user, identity: Identity) -> None:
    """Email the owner that a provider can now sign in to their account."""
    when = await db.scalar(text("SELECT now()"))
    await account_emails.sign_in_added(
        db, user.email, user.name, PROVIDERS[identity.provider].name, identity.email, when
    )


async def _audit(db: AsyncSession, request: Request, user, action: str, summary: str) -> None:
    """An account event, outside any organisation (staff see it)."""
    await audit.record(
        db,
        tenant_id=None,
        actor=user.email,
        actor_kind="member",
        action=action,
        summary=summary,
        target_id=str(user.id),
        request=request,
    )


async def _invited(db: AsyncSession, email: str) -> bool:
    """A live invitation waits for this address: closed sign-up still lets
    the invited person make their account (the provider verified it)."""
    return bool(
        await db.scalar(
            text(
                "SELECT EXISTS (SELECT 1 FROM tenant_members m "
                "JOIN tenants t ON t.id = m.tenant_id "
                "WHERE m.email = :e AND m.user_id IS NULL AND m.invite_hash IS NOT NULL "
                "AND m.invite_expires_at > now() AND t.status = 'active')"
            ),
            {"e": email},
        )
    )


async def resolve_user(identity: Identity, request: Request) -> tuple[uuid.UUID, bool]:
    """(the user this identity signs in, whether the account is new)."""
    provider = PROVIDERS[identity.provider]
    async with ServiceSession() as db, db.begin():
        linked = (
            await db.execute(
                text(
                    "UPDATE user_identities SET last_used_at = now(), email = :e "
                    "WHERE provider = :p AND subject = :s RETURNING user_id"
                ),
                {"p": identity.provider, "s": identity.subject, "e": identity.email},
            )
        ).one_or_none()
        if linked is not None:
            user = await accounts._user_by_id(db, linked.user_id)
            if user.disabled_at is not None:
                raise OAuthError("disabled")
            return user.id, False

        user = await accounts._user_by_email(db, identity.email)
        if user is not None:
            if user.disabled_at is not None:
                raise OAuthError("disabled")
            if user.email_verified_at is None:
                raise OAuthError("account_unverified")
            added = (
                await db.execute(
                    text(
                        "INSERT INTO user_identities "
                        "(user_id, provider, subject, email, last_used_at) "
                        "VALUES (:u, :p, :s, :e, now()) ON CONFLICT DO NOTHING RETURNING id"
                    ),
                    {
                        "u": user.id,
                        "p": identity.provider,
                        "s": identity.subject,
                        "e": identity.email,
                    },
                )
            ).one_or_none()
            if added is None:  # already linked to another account at this provider
                raise OAuthError("other_identity")
            await _audit(
                db,
                request,
                user,
                "account.provider_link",
                f"Linked {provider.name} sign-in (same verified email)",
            )
            await _tell_owner(db, user, identity)
            return user.id, False

        if not settings.SIGNUP_ENABLED and not await _invited(db, identity.email):
            raise OAuthError("signup_closed")
        try:
            await ratelimit.hit("signup-ip", ratelimit.client_ip(request), 10, 3600)
        except HTTPException:
            raise OAuthError("rate_limited") from None
        user_id = (
            await db.execute(
                text(
                    "INSERT INTO users (email, name, password_hash, email_verified_at) "
                    "VALUES (:e, :n, NULL, now()) ON CONFLICT (email) DO NOTHING RETURNING id"
                ),
                {"e": identity.email, "n": (identity.name or "").strip()[:100] or None},
            )
        ).scalar_one_or_none()
        if user_id is None:  # signed up a moment ago in another request
            raise OAuthError("state")
        await db.execute(
            text(
                "INSERT INTO user_identities (user_id, provider, subject, email, last_used_at) "
                "VALUES (:u, :p, :s, :e, now())"
            ),
            {"u": user_id, "p": identity.provider, "s": identity.subject, "e": identity.email},
        )
        user = await accounts._user_by_id(db, user_id)
        await _audit(
            db, request, user, "account.provider_signup", f"Signed up with {provider.name}"
        )
        return user_id, True


async def link(user_id: str, identity: Identity, request: Request) -> None:
    provider = PROVIDERS[identity.provider]
    async with ServiceSession() as db, db.begin():
        user = await accounts._user_by_id(db, user_id)
        if user is None or user.disabled_at is not None:
            raise OAuthError("disabled")
        owner = await db.scalar(
            text("SELECT user_id FROM user_identities WHERE provider = :p AND subject = :s"),
            {"p": identity.provider, "s": identity.subject},
        )
        if owner is not None and str(owner) != str(user.id):
            raise OAuthError("linked_elsewhere")
        if owner is not None:
            return  # linked already
        added = (
            await db.execute(
                text(
                    "INSERT INTO user_identities (user_id, provider, subject, email) "
                    "VALUES (:u, :p, :s, :e) ON CONFLICT DO NOTHING RETURNING id"
                ),
                {
                    "u": user.id,
                    "p": identity.provider,
                    "s": identity.subject,
                    "e": identity.email,
                },
            )
        ).one_or_none()
        if added is None:
            raise OAuthError("already_linked")
        await _audit(
            db,
            request,
            user,
            "account.provider_link",
            f"Linked {provider.name} sign-in ({identity.email})",
        )
        await _tell_owner(db, user, identity)


async def park(browser: str, user_id: uuid.UUID, next_path: str | None, new: bool) -> None:
    """The signed-in-at-the-provider user, waiting for this browser to
    complete (and give a two-factor code, when the account has one)."""
    record = {"user_id": str(user_id), "next": next_path, "new": new}
    await redis.set(_done_key(browser), json.dumps(record), ex=FLOW_TTL)
    await redis.delete(_tries_key(browser))


def _expired() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "code": "oauth_expired",
            "message": "This sign-in has expired or was already used. Start again.",
        },
    )


async def complete(
    browser: str | None, totp_code: str | None, ip: str | None, ua: str | None
) -> tuple[accounts.SignedIn, str]:
    """(the session, where to go next)."""
    if not browser:
        raise _expired()
    raw = await redis.get(_done_key(browser))
    if raw is None:
        raise _expired()
    record = json.loads(raw)
    async with ServiceSession() as db, db.begin():
        user = await accounts._user_by_id(db, record["user_id"])
        if user is None or user.disabled_at is not None:
            await redis.delete(_done_key(browser))
            raise accounts._unauthorized("This account is disabled", "disabled")
        if user.totp_enabled_at is not None:
            accounts.check_lock(user)
            try:
                user = await accounts.second_factor(db, user, totp_code)
            except HTTPException:
                if totp_code:
                    pipe = redis.pipeline()
                    pipe.incr(_tries_key(browser))
                    pipe.expire(_tries_key(browser), FLOW_TTL)
                    tries, _ = await pipe.execute()
                    if int(tries) >= MAX_CODE_TRIES:
                        await redis.delete(_done_key(browser))
                raise
        # Single use: of two requests racing here, one gets the session.
        if not await redis.delete(_done_key(browser)):
            raise _expired()
        await redis.delete(_tries_key(browser))
        await db.execute(
            text("UPDATE users SET failed_logins = 0, locked_until = NULL WHERE id = :u"),
            {"u": user.id},
        )
        session = await accounts.start_session(db, user, ip, ua)
    # Invited people join their team before anything else gets created.
    default = "/invitations" if record.get("new") else "/overview"
    return session, record.get("next") or default


# ── The account page ─────────────────────────────────────────────────────────


async def identities(user_id: str) -> list[dict]:
    async with ServiceSession() as db:
        rows = await db.execute(
            text(
                "SELECT provider, email, created_at, last_used_at FROM user_identities "
                "WHERE user_id = :u ORDER BY created_at"
            ),
            {"u": user_id},
        )
        return [r._asdict() for r in rows]


async def unlink(user_id: str, provider: str, request: Request) -> None:
    """Refused when it's the last way in: no password and no other provider."""
    async with ServiceSession() as db, db.begin():
        user = (
            await db.execute(text("SELECT * FROM users WHERE id = :u FOR UPDATE"), {"u": user_id})
        ).one_or_none()
        if user is None:
            raise accounts._unauthorized("Signed out", "session_ended")
        linked = list(
            await db.scalars(
                text("SELECT provider FROM user_identities WHERE user_id = :u"), {"u": user_id}
            )
        )
        if provider not in linked:
            raise HTTPException(status_code=404, detail="That sign-in isn't linked")
        if user.password_hash is None and len(linked) == 1:
            raise HTTPException(
                status_code=409,
                detail="This is the only way you can sign in. Set a password first, "
                "then unlink it.",
            )
        await db.execute(
            text("DELETE FROM user_identities WHERE user_id = :u AND provider = :p"),
            {"u": user_id, "p": provider},
        )
        name = PROVIDERS[provider].name if provider in PROVIDERS else provider
        await _audit(db, request, user, "account.provider_unlink", f"Unlinked {name} sign-in")
