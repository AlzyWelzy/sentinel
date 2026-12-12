"""Visitors subscribe to a status page's updates by email: double opt-in,
signed links, emails from the jobs worker, unsubscribe."""

import uuid

from sqlalchemy import text

from app import jobs
from app.db import ServiceSession
from app.services import subscriptions

from .conftest import User


async def _page(user: User, allow: bool = True) -> dict:
    slug = f"subs-{uuid.uuid4().hex[:8]}"
    r = await user.request(
        "POST", "/v1/status-pages", json={"slug": slug, "title": "Acme <status>", "items": []}
    )
    assert r.status_code == 201, r.text
    page = r.json()
    if allow:
        body = {k: page[k] for k in ("slug", "title", "description", "show_values", "published")}
        r = await user.request(
            "PUT", f"/v1/status-pages/{page['id']}", json={**body, "allow_subscriptions": True}
        )
        assert r.status_code == 200 and r.json()["allow_subscriptions"], r.text
        page = r.json()
    return page


async def _emails(to: str, kind: str) -> int:
    async with ServiceSession() as db:
        return int(
            await db.scalar(
                text("SELECT count(*) FROM account_emails WHERE to_address = :e AND kind = :k"),
                {"e": to, "k": kind},
            )
            or 0
        )


async def _token(page_id: str, email: str) -> str:
    async with ServiceSession() as db:
        sub_id = await db.scalar(
            text("SELECT id FROM status_subscribers WHERE page_id = :p AND email = :e"),
            {"p": page_id, "e": email},
        )
    assert sub_id is not None
    return subscriptions.token_for(sub_id)


async def test_subscribe_confirm_notify_unsubscribe(alice: User, client):
    page = await _page(alice)
    email = f"visitor-{uuid.uuid4().hex[:8]}@example.com"
    pub = (await client.get(f"/public/status/{page['slug']}")).json()
    assert pub["subscribe"] is True
    assert "Get updates by email" in (await client.get(f"/status/{page['slug']}")).text

    r = await client.post(f"/public/status/{page['slug']}/subscribe", json={"email": email})
    assert r.status_code == 202, r.text
    assert await _emails(email, "status_subscribe") == 1
    token = await _token(page["id"], email)

    # Nothing goes to an unconfirmed address.
    url = f"/v1/status-pages/{page['id']}/updates"
    body = {"kind": "incident", "state": "investigating", "title": "Checkout <errors>"}
    assert (await alice.request("POST", url, json=body)).status_code == 201
    await jobs.status_updates()
    assert await _emails(email, "status_update") == 0

    # GET only shows a button; POST confirms.
    shown = await client.get(f"/public/subscriptions/{token}", params={"action": "confirm"})
    assert shown.status_code == 200 and "Confirm subscription" in shown.text
    assert "Acme &lt;status&gt;" in shown.text
    done = await client.post(f"/public/subscriptions/{token}", params={"action": "confirm"})
    assert done.status_code == 200 and "Subscribed" in done.text
    listed = (await alice.request("GET", f"/v1/status-pages/{page['id']}/subscribers")).json()
    assert [(s["email"], s["confirmed"]) for s in listed] == [(email, True)]

    # A new update, and a state change, are mailed; a change without notify isn't.
    upd = (await alice.request("POST", url, json={**body, "title": "Login slow"})).json()
    await jobs.status_updates()
    assert await _emails(email, "status_update") == 1
    async with ServiceSession() as db:
        payload = await db.scalar(
            text(
                "SELECT payload FROM account_emails "
                "WHERE to_address = :e AND kind = 'status_update'"
            ),
            {"e": email},
        )
    if payload:  # the dev alerter may have sent it already and cleared it
        assert payload["subject"] == "[Acme <status>] Login slow: investigating"
        assert f"/public/subscriptions/{token}?action=unsubscribe" in payload["text"]
        assert "Acme &lt;status&gt;" in payload["html"] and "<status>" not in payload["html"]
    put = f"{url}/{upd['id']}"
    edit = {**body, "title": "Login slow", "state": "resolved"}
    assert (
        await alice.request("PUT", put, json=edit, params={"notify": "false"})
    ).status_code == 200
    await jobs.status_updates()
    assert await _emails(email, "status_update") == 1
    edit["state"] = "monitoring"
    assert (await alice.request("PUT", put, json=edit)).status_code == 200
    await jobs.status_updates()
    assert await _emails(email, "status_update") == 2

    # Subscribing again changes nothing and says the same thing.
    again = await client.post(f"/public/status/{page['slug']}/subscribe", json={"email": email})
    assert again.status_code == 202 and again.json() == r.json()
    assert await _emails(email, "status_subscribe") == 1

    gone = await client.post(f"/public/subscriptions/{token}", params={"action": "unsubscribe"})
    assert gone.status_code == 200 and "Unsubscribed" in gone.text
    assert (await alice.request("GET", f"/v1/status-pages/{page['id']}/subscribers")).json() == []
    assert (await client.get(f"/public/subscriptions/{token}")).status_code == 404


async def test_subscriptions_are_off_unless_allowed(alice: User, client):
    page = await _page(alice, allow=False)
    r = await client.post(
        f"/public/status/{page['slug']}/subscribe", json={"email": "a@example.com"}
    )
    assert r.status_code == 404
    assert "Get updates by email" not in (await client.get(f"/status/{page['slug']}")).text


async def test_bad_input_and_forged_links(alice: User, bob: User, client):
    page = await _page(alice)
    bad = await client.post(f"/public/status/{page['slug']}/subscribe", json={"email": "nope"})
    assert bad.status_code == 422
    form = await client.post(f"/public/status/{page['slug']}/subscribe", data={"email": "nope"})
    assert form.status_code == 422 and "isn't an email address" in form.text
    ok = await client.post(
        f"/public/status/{page['slug']}/subscribe", data={"email": "form@example.com"}
    )
    assert ok.status_code == 200 and "Confirm your email" in ok.text
    token = await _token(page["id"], "form@example.com")
    sub_id, _, mac = token.partition(".")
    for forged in (f"{sub_id}.{'A' * len(mac)}", f"{uuid.uuid4()}.{mac}", "junk"):
        assert (await client.get(f"/public/subscriptions/{forged}")).status_code == 404
        r = await client.post(f"/public/subscriptions/{forged}", params={"action": "unsubscribe"})
        assert r.status_code == 404
    # Another organisation can't see or remove them.
    assert (
        await bob.request("GET", f"/v1/status-pages/{page['id']}/subscribers")
    ).status_code == 404
