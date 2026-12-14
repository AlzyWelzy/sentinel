"""Sign in with Google or GitHub, end to end through the HTTP API, with the
providers' token and user endpoints played by an httpx.MockTransport that
checks the PKCE verifier, the redirect URI and the client secret."""

import base64
import hashlib
import json
import time
import uuid
from urllib.parse import parse_qs, urlparse

import httpx
import pyotp
import pytest
from sqlalchemy import text

from app.auth import native
from app.config import settings
from app.db import ServiceSession
from app.main import app
from app.services import oauth

from .conftest import TEST_PASSWORD, emailed_token, ensure_user

CSRF = {"X-Requested-With": "sentinel"}


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def id_token(claims: dict) -> str:
    """Shaped like Google's; the signature isn't checked (it came over TLS
    from the token endpoint), the claims are."""
    header = _b64(json.dumps({"alg": "RS256", "kid": "test"}).encode())
    return f"{header}.{_b64(json.dumps(claims).encode())}.c2lnbmF0dXJl"


class FakeProviders:
    """Google and GitHub: what the person consented as, and the codes
    handed out for each authorize URL the API built."""

    def __init__(self) -> None:
        self.google = {
            "sub": uuid.uuid4().hex,
            "email": f"g-{uuid.uuid4().hex[:8]}@example.com",
            "email_verified": True,
            "name": "Grace",
        }
        self.github_user = {"id": uuid.uuid4().int % 10**12, "login": "gh", "name": None}
        self.github_emails = [
            {"email": f"h-{uuid.uuid4().hex[:8]}@example.com", "primary": True, "verified": True}
        ]
        self.codes: dict[str, dict] = {}

    def authorize(self, url: str) -> tuple[str, str]:
        """The person says yes: (code, state)."""
        q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
        assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
        code = uuid.uuid4().hex
        self.codes[code] = q
        return code, q["state"]

    def handle(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url in (oauth.PROVIDERS["google"].token_url, oauth.PROVIDERS["github"].token_url):
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            q = self.codes.pop(form.get("code", ""), None)
            if (
                q is None
                or _b64(hashlib.sha256(form["code_verifier"].encode()).digest())
                != q["code_challenge"]
                or form["redirect_uri"] != q["redirect_uri"]
                or form["client_secret"] != f"{q['client_id']}-secret"
            ):
                return httpx.Response(400, json={"error": "invalid_grant"})
            if "google" in url:
                claims = self.google | {
                    "iss": "https://accounts.google.com",
                    "aud": q["client_id"],
                    "exp": int(time.time()) + 3600,
                    "nonce": q["nonce"],
                }
                return httpx.Response(200, json={"access_token": "g", "id_token": id_token(claims)})
            return httpx.Response(200, json={"access_token": "gho_test", "token_type": "bearer"})
        if request.headers.get("authorization") != "Bearer gho_test":
            return httpx.Response(401, json={"message": "Bad credentials"})
        if url == f"{oauth.GITHUB_API}/user":
            return httpx.Response(200, json=self.github_user)
        if url == f"{oauth.GITHUB_API}/user/emails":
            return httpx.Response(200, json=self.github_emails)
        return httpx.Response(404)


@pytest.fixture
def providers(monkeypatch) -> FakeProviders:
    for name in ("GOOGLE", "GITHUB"):
        monkeypatch.setattr(settings, f"{name}_CLIENT_ID", f"{name.lower()}-client")
        monkeypatch.setattr(settings, f"{name}_CLIENT_SECRET", f"{name.lower()}-client-secret")
    fake = FakeProviders()
    monkeypatch.setattr(oauth, "transport", httpx.MockTransport(fake.handle))
    return fake


def browser() -> httpx.AsyncClient:
    """Another browser, with its own cookies."""
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def go_to_provider(client, provider: str, next_path: str | None = None) -> str:
    r = await client.post(f"/auth/oauth/{provider}/start", json={"next": next_path}, headers=CSRF)
    assert r.status_code == 200, r.text
    return r.json()["authorize_url"]


def landed(r: httpx.Response) -> tuple[str, dict]:
    """Where the callback sent the browser: (path, query)."""
    assert r.status_code == 303, r.text
    loc = urlparse(r.headers["location"])
    assert f"{loc.scheme}://{loc.netloc}" == settings.PUBLIC_APP_URL
    return loc.path, {k: v[0] for k, v in parse_qs(loc.query).items()}


async def come_back(client, fake: FakeProviders, provider: str, url: str) -> tuple[str, dict]:
    code, state = fake.authorize(url)
    r = await client.get(f"/auth/oauth/{provider}/callback", params={"code": code, "state": state})
    return landed(r)


async def sign_in_with(
    client, fake: FakeProviders, provider: str = "google", next_path: str | None = None
) -> tuple[str, dict]:
    url = await go_to_provider(client, provider, next_path)
    return await come_back(client, fake, provider, url)


async def complete(client, code: str | None = None) -> httpx.Response:
    return await client.post("/auth/oauth/complete", json={"totp_code": code}, headers=CSRF)


async def identities_of(email: str) -> list[tuple[str, str]]:
    async with ServiceSession() as db:
        rows = await db.execute(
            text(
                "SELECT i.provider, i.subject FROM user_identities i "
                "JOIN users u ON u.id = i.user_id WHERE u.email = :e ORDER BY i.provider"
            ),
            {"e": email},
        )
        return [(r.provider, r.subject) for r in rows]


async def notices_to(email: str) -> list[dict]:
    """The sign-in-added emails queued for an address. A dev alerter running
    next to the tests may have sent one already (and cleared its payload)."""
    async with ServiceSession() as db:
        rows = await db.execute(
            text(
                "SELECT status, payload FROM account_emails "
                "WHERE to_address = :e AND kind = 'sign_in_added' ORDER BY created_at"
            ),
            {"e": email},
        )
        return [r.payload if r.status == "pending" else {"sent": True} for r in rows]


def bearer(session: dict) -> dict:
    return {"Authorization": f"Bearer {session['access_token']}"}


async def test_providers_are_off_until_configured(client, monkeypatch):
    for name in ("GOOGLE", "GITHUB"):
        monkeypatch.setattr(settings, f"{name}_CLIENT_ID", "")
    assert (await client.get("/auth/providers")).json() == []
    r = await client.post("/auth/oauth/google/start", json={}, headers=CSRF)
    assert r.status_code == 404
    monkeypatch.setattr(settings, "GITHUB_CLIENT_ID", "id")
    monkeypatch.setattr(settings, "GITHUB_CLIENT_SECRET", "secret")
    assert (await client.get("/auth/providers")).json() == [{"id": "github", "name": "GitHub"}]


async def test_start_builds_a_pkce_request_bound_to_this_browser(client, providers):
    # Starting needs the header a cross-site form can't send.
    assert (await client.post("/auth/oauth/google/start", json={})).status_code == 403
    url = await go_to_provider(client, "google")
    q = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert url.startswith("https://accounts.google.com/")
    assert q["redirect_uri"] == f"{settings.PUBLIC_APP_URL}/api/auth/oauth/google/callback"
    assert q["client_id"] == "google-client" and q["scope"] == "openid email profile"
    assert len(q["code_challenge"]) == 43 and q["nonce"] and q["state"]
    assert client.cookies.get("pg_oauth")


async def test_a_new_person_signs_up_with_google(client, providers):
    path, query = await sign_in_with(client, providers, "google")
    assert (path, query) == ("/oauth", {})
    r = await complete(client)
    assert r.status_code == 200, r.text
    session = r.json()
    user = session["user"]
    assert user["email"] == providers.google["email"] and user["name"] == "Grace"
    assert user["email_verified"] and not user["has_password"]
    assert await notices_to(user["email"]) == []  # a new account, not an added sign-in
    assert session["next"] == "/invitations"  # invited people join their team first
    assert "pg_refresh" in client.cookies
    # Like a native sign-up: the first visit makes their organisation.
    me = (await client.get("/v1/me", headers=bearer(session))).json()
    assert me["role"] == "owner" and me["email"] == user["email"]
    linked = (await client.get("/auth/identities", headers=bearer(session))).json()
    assert [(i["provider"], i["email"]) for i in linked] == [("google", user["email"])]
    # No password: password sign-in doesn't work, whatever is typed.
    r = await client.post("/auth/login", json={"email": user["email"], "password": "x" * 12})
    assert r.status_code == 401
    # Completing is single use.
    assert (await complete(client)).json()["detail"]["code"] == "oauth_expired"


async def test_a_linked_person_signs_in_again_and_keeps_where_they_were_going(client, providers):
    await sign_in_with(client, providers, "github")
    first = (await complete(client)).json()
    assert first["user"]["email"] == providers.github_emails[0]["email"]
    assert first["user"]["name"] == "gh"  # GitHub login when no display name
    # Same GitHub account, even with a new primary address there.
    providers.github_emails[0]["email"] = f"moved-{uuid.uuid4().hex[:6]}@example.com"
    async with browser() as other:
        await sign_in_with(other, providers, "github", "/invite?token=abc123")
        again = (await complete(other)).json()
    assert again["user"]["id"] == first["user"]["id"]
    assert again["next"] == "/invite?token=abc123"
    # Only paths on this site.
    async with browser() as other:
        await sign_in_with(other, providers, "github", "//evil.example.com/x")
        assert (await complete(other)).json()["next"] == "/overview"


async def test_links_to_an_existing_account_with_the_same_verified_email(client, providers):
    uid = str(uuid.uuid4())
    await ensure_user(uid, providers.google["email"])
    path, query = await sign_in_with(client, providers, "google")
    assert query == {}
    session = (await complete(client)).json()
    assert session["user"]["id"] == uid and session["user"]["has_password"]
    assert await identities_of(providers.google["email"]) == [("google", providers.google["sub"])]
    # The password still works, and the link is in the audit log.
    r = await client.post(
        "/auth/login", json={"email": providers.google["email"], "password": TEST_PASSWORD}
    )
    assert r.status_code == 200
    async with ServiceSession() as db:
        actions = list(
            await db.scalars(
                text("SELECT action FROM audit_events WHERE target_id = :u"), {"u": uid}
            )
        )
    assert actions == ["account.provider_link"]
    # The owner is told, with what to do if it wasn't them.
    (notice,) = await notices_to(providers.google["email"])
    if "sent" not in notice:
        assert notice["subject"] == "Google sign-in was added to your Sentinel account"
        assert providers.google["email"] in notice["text"] and " UTC" in notice["text"]
        assert "Sign-in methods" in notice["text"] and "reset your password" in notice["text"]
        assert f"{settings.PUBLIC_APP_URL}/settings" in notice["html"]
    # Signing in again through the link isn't news.
    async with browser() as other:
        await sign_in_with(other, providers, "google")
        assert (await complete(other)).status_code == 200
    assert len(await notices_to(providers.google["email"])) == 1


async def test_an_unverified_account_with_that_email_is_not_taken_over(client, providers):
    # Someone signed up with this address and a password of their own, and
    # never confirmed it. Signing in with Google must not hand them the
    # account (or the account to them).
    email = providers.google["email"]
    r = await client.post("/auth/signup", json={"email": email, "password": "someone else's pw"})
    assert r.status_code == 202
    path, query = await sign_in_with(client, providers, "google")
    assert (path, query) == ("/oauth", {"error": "account_unverified", "provider": "google"})
    assert await identities_of(email) == []
    assert (await complete(client)).status_code == 400
    async with ServiceSession() as db:
        verified = await db.scalar(
            text("SELECT email_verified_at FROM users WHERE email = :e"), {"e": email}
        )
    assert verified is None


async def test_provider_addresses_must_be_verified(client, providers):
    providers.google["email_verified"] = False
    assert (await sign_in_with(client, providers, "google"))[1]["error"] == "email_unverified"
    # GitHub: the primary address, verified; a verified secondary one isn't enough.
    providers.github_emails = [
        {"email": "primary@example.com", "primary": True, "verified": False},
        {"email": "other@example.com", "primary": False, "verified": True},
    ]
    assert (await sign_in_with(client, providers, "github"))[1]["error"] == "email_unverified"


async def test_google_id_token_must_be_for_this_flow(client, providers, monkeypatch):
    # A token minted for another flow (wrong nonce) is refused.
    real = providers.handle

    def wrong_nonce(request: httpx.Request) -> httpx.Response:
        r = real(request)
        if "id_token" in r.content.decode():
            body = json.loads(r.content)
            claims = json.loads(base64.urlsafe_b64decode(body["id_token"].split(".")[1] + "=="))
            body["id_token"] = id_token(claims | {"nonce": "another flow"})
            return httpx.Response(200, json=body)
        return r

    monkeypatch.setattr(oauth, "transport", httpx.MockTransport(wrong_nonce))
    assert (await sign_in_with(client, providers, "google"))[1]["error"] == "provider"


async def test_state_is_single_use_and_bound_to_the_browser(client, providers):
    url = await go_to_provider(client, "google")
    code, state = providers.authorize(url)
    # Another browser can't finish a flow this one started (login CSRF),
    # with no flow cookie or with its own.
    async with browser() as other:
        r = await other.get("/auth/oauth/google/callback", params={"code": code, "state": state})
        assert landed(r)[1]["error"] == "state"
        await go_to_provider(other, "google")
        r = await other.get("/auth/oauth/google/callback", params={"code": code, "state": state})
        assert landed(r)[1]["error"] == "state"
    # ...and trying burned it.
    r = await client.get("/auth/oauth/google/callback", params={"code": code, "state": state})
    assert landed(r)[1]["error"] == "state"

    url = await go_to_provider(client, "google")
    code, state = providers.authorize(url)
    r = await client.get("/auth/oauth/google/callback", params={"code": code, "state": state})
    assert landed(r) == ("/oauth", {})
    # Replayed.
    r = await client.get("/auth/oauth/google/callback", params={"code": code, "state": state})
    assert landed(r)[1]["error"] == "state"
    # Made up, missing, or for the other provider.
    r = await client.get("/auth/oauth/google/callback", params={"code": code, "state": "nope"})
    assert landed(r)[1]["error"] == "state"
    r = await client.get("/auth/oauth/google/callback", params={"code": code})
    assert landed(r)[1]["error"] == "state"
    url = await go_to_provider(client, "google")
    code, state = providers.authorize(url)
    r = await client.get("/auth/oauth/github/callback", params={"code": code, "state": state})
    assert landed(r)[1]["error"] == "state"
    # Cancelled at the provider.
    url = await go_to_provider(client, "google")
    _, state = providers.authorize(url)
    r = await client.get(
        "/auth/oauth/google/callback", params={"error": "access_denied", "state": state}
    )
    assert landed(r)[1]["error"] == "denied"


async def test_two_factor_is_still_required(client, providers):
    uid = str(uuid.uuid4())
    await ensure_user(uid, providers.google["email"])
    secret = pyotp.random_base32()
    async with ServiceSession() as db, db.begin():
        await db.execute(
            text("UPDATE users SET totp_secret = :s, totp_enabled_at = now() WHERE id = :u"),
            {"s": native.encrypt_secret(secret), "u": uid},
        )
    assert (await sign_in_with(client, providers, "google"))[1] == {}
    r = await complete(client)
    assert r.status_code == 401 and r.json()["detail"]["code"] == "totp_required"
    assert "pg_refresh" not in client.cookies
    r = await complete(client, "000000" if pyotp.TOTP(secret).now() != "000000" else "111111")
    assert r.status_code == 401 and r.json()["detail"]["code"] == "totp_invalid"
    r = await complete(client, pyotp.TOTP(secret).now())
    assert r.status_code == 200 and r.json()["user"]["id"] == uid
    assert (await complete(client, pyotp.TOTP(secret).now())).status_code == 400


async def test_wrong_codes_end_the_attempt(client, providers):
    uid = str(uuid.uuid4())
    await ensure_user(uid, providers.google["email"])
    secret = pyotp.random_base32()
    async with ServiceSession() as db, db.begin():
        await db.execute(
            text("UPDATE users SET totp_secret = :s, totp_enabled_at = now() WHERE id = :u"),
            {"s": native.encrypt_secret(secret), "u": uid},
        )
    await sign_in_with(client, providers, "google")
    wrong = "000000" if pyotp.TOTP(secret).now() != "000000" else "111111"
    for _ in range(oauth.MAX_CODE_TRIES):
        await complete(client, wrong)
    r = await complete(client, pyotp.TOTP(secret).now())
    assert r.status_code in (400, 429)  # expired, or the account slowed down


async def test_linking_and_unlinking_from_the_account_page(client, providers):
    await sign_in_with(client, providers, "google")
    session = (await complete(client)).json()
    h = bearer(session)
    # The only way in can't be removed.
    r = await client.delete("/auth/identities/google", headers=h)
    assert r.status_code == 409
    # Link GitHub too: back to the account page.
    r = await client.post("/auth/oauth/github/link", headers=h)
    assert r.status_code == 200
    path, query = await come_back(client, providers, "github", r.json()["authorize_url"])
    assert (path, query) == ("/settings", {"linked": "github"})
    (notice,) = await notices_to(session["user"]["email"])
    if "sent" not in notice:
        assert notice["subject"] == "GitHub sign-in was added to your Sentinel account"
        assert providers.github_emails[0]["email"] in notice["text"]
    linked = (await client.get("/auth/identities", headers=h)).json()
    assert sorted(i["provider"] for i in linked) == ["github", "google"]
    assert (await client.delete("/auth/identities/google", headers=h)).status_code == 204
    assert (await client.delete("/auth/identities/google", headers=h)).status_code == 404
    assert (await client.delete("/auth/identities/github", headers=h)).status_code == 409
    # Once they have a password, the last provider can go.
    async with ServiceSession() as db, db.begin():
        await db.execute(
            text("UPDATE users SET password_hash = :p WHERE id = :u"),
            {"p": native.hash_password(TEST_PASSWORD), "u": session["user"]["id"]},
        )
    assert (await client.delete("/auth/identities/github", headers=h)).status_code == 204


async def test_an_identity_links_to_one_account_only(client, providers, alice):
    await sign_in_with(client, providers, "github")
    assert (await complete(client)).status_code == 200
    # Alice tries to link the same GitHub account to hers.
    r = await alice.request("POST", "/auth/oauth/github/link")
    path, query = await come_back(client, providers, "github", r.json()["authorize_url"])
    assert path == "/settings" and query["oauth_error"] == "linked_elsewhere"
    assert await identities_of(alice.email) == []


async def test_closed_sign_up_still_lets_linked_people_in(client, providers, monkeypatch):
    await sign_in_with(client, providers, "google")
    assert (await complete(client)).status_code == 200
    monkeypatch.setattr(settings, "SIGNUP_ENABLED", False)
    async with browser() as other:
        assert (await sign_in_with(other, providers, "google"))[1] == {}
        assert (await complete(other)).status_code == 200
    providers.google = providers.google | {"sub": "someone-new", "email": "new@example.com"}
    assert (await sign_in_with(client, providers, "google"))[1]["error"] == "signup_closed"


async def test_people_without_a_password_can_ask_for_one(client, providers):
    await sign_in_with(client, providers, "google")
    session = (await complete(client)).json()
    r = await client.post("/auth/password/set-link", headers=bearer(session))
    assert r.status_code == 202
    async with ServiceSession() as db:
        kinds = list(
            await db.scalars(
                text("SELECT kind FROM account_emails WHERE to_address = :e"),
                {"e": session["user"]["email"]},
            )
        )
    assert kinds == ["reset_password"]


def test_next_is_a_path_on_this_site_only():
    assert oauth.safe_next("/invite?token=abc") == "/invite?token=abc"
    assert oauth.safe_next("/logs?q=disk full") == "/logs?q=disk full"
    # Browsers drop tabs and newlines in URLs: these are //evil.example.com.
    for path in (
        "/\t/evil.example.com",
        "/\n/evil.example.com",
        "/\r/evil.example.com",
        "/\\evil.example.com",
        "//evil.example.com",
        "https://evil.example.com",
        "/\x00x",
        "/\x7fx",
    ):
        assert oauth.safe_next(path) is None, repr(path)


async def test_a_next_with_a_tab_does_not_leave_the_site(client, providers):
    await sign_in_with(client, providers, "google", "/\t/evil.example.com")
    assert (await complete(client)).json()["next"] == "/invitations"


async def test_the_callback_gives_the_browser_time_to_finish(client, providers):
    # A long stay at the provider (making an account, its own two-factor)
    # must still leave time to finish here: the cookie is renewed.
    url = await go_to_provider(client, "google")
    code, state = providers.authorize(url)
    r = await client.get("/auth/oauth/google/callback", params={"code": code, "state": state})
    assert landed(r) == ("/oauth", {})
    cookie = r.headers["set-cookie"]
    assert "pg_oauth_done=" in cookie and f"Max-Age={oauth.FLOW_TTL}" in cookie
    assert "Path=/auth/oauth" in cookie and "HttpOnly" in cookie
    assert (await complete(client)).status_code == 200


async def test_a_planted_browser_cookie_does_not_hand_over_the_sign_in(client, providers):
    # Someone who set pg_oauth from a sibling subdomain knows its value. The
    # sign-in finishes under a secret the callback makes, so that value
    # can't finish it from another browser.
    planted = "p" * 40
    client.cookies.set("pg_oauth", planted, path="/auth/oauth")
    url = await go_to_provider(client, "google")
    code, state = providers.authorize(url)
    r = await client.get("/auth/oauth/google/callback", params={"code": code, "state": state})
    assert landed(r) == ("/oauth", {})
    async with browser() as attacker:
        attacker.cookies.set("pg_oauth", planted, path="/auth/oauth")
        r = await attacker.post("/auth/oauth/complete", json={}, headers=CSRF)
        assert r.status_code == 400, r.text
    assert (await complete(client)).status_code == 200


async def _passwordless(client, providers) -> tuple[dict, dict]:
    await sign_in_with(client, providers, "google")
    session = (await complete(client)).json()
    assert not session["user"]["has_password"]
    return session, bearer(session)


async def test_accounts_without_a_password_are_told_to_set_one(client, providers):
    session, h = await _passwordless(client, providers)
    uid = session["user"]["id"]
    # Two-factor can be turned on without a password...
    secret = (await client.post("/auth/totp/setup", headers=h)).json()["secret"]
    r = await client.post("/auth/totp/enable", json={"code": pyotp.TOTP(secret).now()}, headers=h)
    assert r.status_code == 200
    # ...but what asks for one says there isn't one, not that it's wrong.
    attempts = [
        ("/auth/me/delete", {"password": "anything at all"}),
        ("/auth/totp/disable", {"password": "anything", "code": pyotp.TOTP(secret).now()}),
        ("/auth/totp/recovery-codes", {"password": "anything", "code": pyotp.TOTP(secret).now()}),
        ("/auth/password/change", {"current_password": "x", "new_password": "new password 1"}),
    ]
    for path, body in attempts:
        r = await client.post(path, json=body, headers=h)
        assert r.status_code == 409, (path, r.text)
        assert r.json()["detail"]["code"] == "no_password", path
    async with ServiceSession() as db:
        assert await db.scalar(text("SELECT count(*) FROM users WHERE id = :u"), {"u": uid}) == 1
    # Once the emailed link sets one, deleting works (and takes the links with it).
    assert (await client.post("/auth/password/set-link", headers=h)).status_code == 202
    token = await emailed_token(session["user"]["email"], "reset_password")
    r = await client.post("/auth/password/reset", json={"token": token, "password": TEST_PASSWORD})
    assert r.status_code == 204
    async with browser() as other:
        await sign_in_with(other, providers, "google")
        again = (await complete(other, pyotp.TOTP(secret).now())).json()
        r = await other.post(
            "/auth/me/delete", json={"password": TEST_PASSWORD}, headers=bearer(again)
        )
        assert r.status_code == 204, r.text
    assert await identities_of(session["user"]["email"]) == []


async def test_password_guesses_do_not_lock_out_an_account_without_one(client, providers):
    session, h = await _passwordless(client, providers)
    email, uid = session["user"]["email"], session["user"]["id"]
    secret = (await client.post("/auth/totp/setup", headers=h)).json()["secret"]
    await client.post("/auth/totp/enable", json={"code": pyotp.TOTP(secret).now()}, headers=h)
    # Someone types passwords at the address: none can work, none count.
    for _ in range(7):
        r = await client.post("/auth/login", json={"email": email, "password": "guess 123456"})
        assert r.status_code == 401
    async with ServiceSession() as db:
        row = (
            await db.execute(
                text("SELECT failed_logins, locked_until FROM users WHERE id = :u"), {"u": uid}
            )
        ).one()
    assert (row.failed_logins, row.locked_until) == (0, None)
    # The owner still gets in with Google and their code.
    async with browser() as other:
        await sign_in_with(other, providers, "google")
        assert (await complete(other, pyotp.TOTP(secret).now())).status_code == 200


async def test_closed_sign_up_still_lets_invited_people_sign_up(
    client, providers, monkeypatch, alice
):
    monkeypatch.setattr(settings, "SIGNUP_ENABLED", False)
    invited = providers.google["email"]
    r = await alice.request("POST", "/v1/members", json={"email": invited, "role": "viewer"})
    assert r.status_code == 201, r.text
    await sign_in_with(client, providers, "google", "/invite?token=x")
    session = (await complete(client)).json()
    assert session["user"]["email"] == invited
    pending = (await client.get("/auth/invitations/pending", headers=bearer(session))).json()
    assert [p["id"] for p in pending] == [r.json()["id"]]
    # Someone not invited still can't.
    providers.google = providers.google | {"sub": uuid.uuid4().hex, "email": "nobody@example.com"}
    async with browser() as other:
        assert (await sign_in_with(other, providers, "google"))[1]["error"] == "signup_closed"


async def test_a_provider_address_in_another_case_finds_the_account(client, providers):
    uid = str(uuid.uuid4())
    await ensure_user(uid, providers.google["email"])
    providers.google["email"] = f"  {providers.google['email'].upper()} "
    await sign_in_with(client, providers, "google")
    assert (await complete(client)).json()["user"]["id"] == uid


async def test_linking_a_second_account_at_the_same_provider_is_refused(client, providers):
    session, h = await _passwordless(client, providers)
    r = await client.post("/auth/oauth/github/link", headers=h)
    assert (await come_back(client, providers, "github", r.json()["authorize_url"]))[1] == {
        "linked": "github"
    }
    # The same GitHub account again: nothing changes.
    r = await client.post("/auth/oauth/github/link", headers=h)
    assert (await come_back(client, providers, "github", r.json()["authorize_url"]))[1] == {
        "linked": "github"
    }
    # Another GitHub account: unlink the first one before.
    providers.github_user = providers.github_user | {"id": providers.github_user["id"] + 1}
    r = await client.post("/auth/oauth/github/link", headers=h)
    path, query = await come_back(client, providers, "github", r.json()["authorize_url"])
    assert path == "/settings" and query["oauth_error"] == "already_linked"
    assert len(await identities_of(session["user"]["email"])) == 2


async def test_a_provider_error_without_a_state_says_cancelled(client, providers):
    r = await client.get("/auth/oauth/github/callback", params={"error": "access_denied"})
    assert landed(r) == ("/oauth", {"error": "denied", "provider": "github"})
    r = await client.get("/auth/oauth/nope/callback", params={"code": "x", "state": "y"})
    assert landed(r)[1]["error"] == "off"
