import hashlib
import hmac
import json
import time
import uuid
from pathlib import Path
from typing import cast

import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.services import billing
from tests.conftest import User

HOOK_SECRET = "razorpay-test-webhook-secret"


def test_catalog_matches_ingest_copy():
    root = Path(__file__).resolve().parents[2]
    assert (root / "proto" / "plans.json").read_bytes() == billing.PATH.read_bytes()


def test_plan_lookup():
    assert billing.plan("pro")["limits"]["hosts"] == 50
    assert billing.plan("nope")["id"] == "free"
    assert billing.plan("grandfathered")["limits"]["hosts"] is None


@pytest.fixture
def billing_on(monkeypatch):
    monkeypatch.setattr(settings, "RAZORPAY_KEY_ID", "rzp_test_x")
    monkeypatch.setattr(settings, "RAZORPAY_KEY_SECRET", "secret")
    monkeypatch.setattr(settings, "RAZORPAY_WEBHOOK_SECRET", HOOK_SECRET)


async def page(user: User, slug: str):
    return await user.request("POST", "/v1/status-pages", json={"slug": slug, "title": slug})


async def test_no_limits_while_billing_is_off(alice: User):
    for i in range(3):
        assert (await page(alice, f"off-{alice.uid[:8]}-{i}")).status_code == 201
    assert (await alice.request("GET", "/v1/billing")).json()["enabled"] is False


async def test_free_plan_limit_and_webhook_upgrade(alice: User, client, billing_on):
    b = (await alice.request("GET", "/v1/billing")).json()
    assert b["enabled"] and b["plan"]["id"] == "free"
    assert (await page(alice, f"one-{alice.uid[:8]}")).status_code == 201
    over = await page(alice, f"two-{alice.uid[:8]}")
    assert over.status_code == 402 and "Free plan includes 1 status pages" in over.json()["detail"]

    tenant_id = (await alice.request("GET", "/v1/me/accounts")).json()[0]["tenant_id"]

    def hook(event: str, sub_id: str = "sub_1", created: int | None = None):
        body = json.dumps(
            {
                "event": event,
                "created_at": created or int(time.time()),
                "payload": {
                    "subscription": {
                        "entity": {
                            "id": sub_id,
                            "current_end": int(time.time()) + 30 * 86400,
                            "notes": {"tenant_id": tenant_id, "plan": "pro"},
                        }
                    }
                },
            }
        ).encode()
        sig = hmac.new(HOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
        return body, {"x-razorpay-signature": sig, "content-type": "application/json"}

    body, headers = hook("subscription.activated")
    assert (
        await client.post(
            "/webhooks/razorpay", content=body, headers={**headers, "x-razorpay-signature": "bad"}
        )
    ).status_code == 401
    assert (
        await client.post("/webhooks/razorpay", content=body, headers=headers)
    ).status_code == 204
    b = (await alice.request("GET", "/v1/billing")).json()
    assert b["plan"]["id"] == "pro" and b["subscribed"] and b["renews_at"]
    assert (await page(alice, f"two-{alice.uid[:8]}")).status_code == 201

    body, headers = hook("subscription.cancelled", created=int(time.time()) + 1)
    assert (
        await client.post("/webhooks/razorpay", content=body, headers=headers)
    ).status_code == 204
    # A replay of the same event changes nothing a second time.
    assert (
        await client.post("/webhooks/razorpay", content=body, headers=headers)
    ).status_code == 204
    b = (await alice.request("GET", "/v1/billing")).json()
    assert b["plan"]["id"] == "free" and b["plan_status"] == "cancelled" and not b["subscribed"]


async def test_only_owner_subscribes(alice: User, billing_on):
    r = await alice.request("POST", "/v1/billing/subscribe", json={"plan": "pro"})
    # The owner gets past the role check; without RAZORPAY_PLAN_PRO it can't be bought.
    assert r.status_code == 409


class _DB:
    """Just enough of a session for the history helpers: one tenant's plan."""

    def __init__(self, plan: str):
        self.plan = plan

    async def get(self, model, key):
        from types import SimpleNamespace

        return SimpleNamespace(plan=self.plan)


T = uuid.uuid4()


def _db(plan: str) -> AsyncSession:
    return cast(AsyncSession, _DB(plan))


async def test_history_follows_the_plan(billing_on):
    now = int(time.time())
    day = 86400
    free, business = _db("free"), _db("grandfathered")
    # Free keeps 30 days of metrics and 3 of logs: older starts move up to the limit.
    start = await billing.history_start(free, T, "metrics", now - 60 * day, now)
    assert now - 30 * day - 5 <= start <= now - 30 * day + 5
    assert await billing.history_start(free, T, "logs", now - day, now) == now - day
    with pytest.raises(HTTPException) as e:
        await billing.history_start(free, T, "logs", now - 10 * day, now - 5 * day)
    assert "Free plan keeps 3 days of logs and traces" in str(e.value.detail)
    with pytest.raises(HTTPException):
        await billing.require_history(free, T, "metrics", 90 * day)
    await billing.require_history(free, T, "metrics", 30 * day)
    # No limit on the early-account plan.
    assert await billing.history_start(business, T, "metrics", 0, now) == 0


async def test_no_history_limit_while_billing_is_off():
    assert await billing.history_start(_db("free"), T, "logs", 0, 10) == 0


async def test_check_chart_past_the_plan_is_refused(alice: User, billing_on):
    body = {"name": "site", "type": "http", "target": "https://example.com", "on_probes": True}
    r = await alice.request("POST", "/v1/checks", json=body)
    assert r.status_code == 201, r.text
    cid = r.json()["id"]
    far = await alice.request("GET", f"/v1/checks/{cid}/metrics", params={"range": "90d"})
    assert far.status_code == 402 and "30 days of metrics" in far.json()["detail"]
    near = await alice.request("GET", f"/v1/checks/{cid}/metrics", params={"range": "7d"})
    assert near.status_code in (200, 503)
