"""Emails about the account itself: verification, password reset, invitations.

They're queued in account_emails, in the caller's transaction, and the
alerter sends them through the same SMTP sender and retries as alerts. The
API never talks to a mail server itself.
"""

import json
from datetime import UTC, datetime
from urllib.parse import quote

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.services import email_layout as layout

PRODUCT = "Sentinel"


def _link(path: str, token: str) -> str:
    return f"{settings.PUBLIC_APP_URL.rstrip('/')}{path}?token={quote(token)}"


def render(heading: str, paragraphs: list[str], button: tuple[str, str] | None) -> tuple[str, str]:
    """The plain-text and HTML bodies of one account email."""
    lines = [heading, "", *paragraphs]
    if button:
        lines += ["", f"{button[0]}: {button[1]}"]
    lines += ["", f"— {PRODUCT}"]
    body = layout.heading(heading) + "".join(
        layout.para(p, top=16 if i else 12) for i, p in enumerate(paragraphs)
    )
    if button:
        body += layout.buttons(button) + layout.link_fallback(button[1])
    page = layout.page(
        title=heading,
        preheader=next((p for p in paragraphs if not p.startswith("Hi")), heading),
        body_html=body,
        footer_html=(
            f"Sent by {PRODUCT} about your account. "
            "You get these emails because this address was used to sign up or was invited."
        ),
    )
    return "\n".join(lines), page


async def queue(db: AsyncSession, to: str, kind: str, subject: str, txt: str, htm: str) -> None:
    """Queue one email for the alerter to send (service-role session)."""
    await db.execute(
        text(
            "INSERT INTO account_emails (to_address, kind, payload) "
            "VALUES (:to, :k, CAST(:p AS jsonb))"
        ),
        {"to": to, "k": kind, "p": json.dumps({"subject": subject, "text": txt, "html": htm})},
    )


def _hello(name: str | None) -> str:
    return f"Hi {name}," if name else "Hi,"


async def verify_email(db: AsyncSession, to: str, name: str | None, token: str) -> None:
    txt, htm = render(
        "Confirm your email",
        [
            _hello(name),
            f"Confirm this address to finish creating your {PRODUCT} account. "
            "The link works for 24 hours.",
            "If you didn't sign up, ignore this email.",
        ],
        ("Confirm email", _link("/verify", token)),
    )
    await queue(db, to, "verify_email", f"Confirm your {PRODUCT} email", txt, htm)


async def already_registered(db: AsyncSession, to: str, name: str | None) -> None:
    txt, htm = render(
        "You already have an account",
        [
            _hello(name),
            "Someone tried to sign up with this address, which already has an account.",
            "If that was you, sign in instead, or reset your password if you've forgotten it.",
        ],
        ("Sign in", f"{settings.PUBLIC_APP_URL.rstrip('/')}/login"),
    )
    await queue(db, to, "verify_email", f"Your {PRODUCT} account", txt, htm)


async def reset_password(db: AsyncSession, to: str, name: str | None, token: str) -> None:
    txt, htm = render(
        "Reset your password",
        [
            _hello(name),
            "Use the link below to choose a new password. It works for an hour, once.",
            "If you didn't ask for this, ignore this email: your password stays the same.",
        ],
        ("Choose a new password", _link("/reset", token)),
    )
    await queue(db, to, "reset_password", f"Reset your {PRODUCT} password", txt, htm)


async def password_changed(db: AsyncSession, to: str, name: str | None) -> None:
    txt, htm = render(
        "Your password was changed",
        [
            _hello(name),
            "The password for your account was just changed, and every browser was signed out.",
            "If this wasn't you, reset your password now.",
        ],
        ("Reset password", f"{settings.PUBLIC_APP_URL.rstrip('/')}/forgot"),
    )
    await queue(db, to, "password_changed", f"Your {PRODUCT} password was changed", txt, htm)


async def invitation(
    db: AsyncSession, to: str, inviter: str, org: str, role: str, token: str
) -> None:
    txt, htm = render(
        f"Join {org} on {PRODUCT}",
        [
            f"{inviter} invited you to the {org} organisation as {role}.",
            "The invitation works for 7 days. You'll sign in or create an account with "
            "this email address to accept it.",
        ],
        ("Accept invitation", _link("/invite", token)),
    )
    await queue(db, to, "invitation", f"{inviter} invited you to {org}", txt, htm)


async def sign_in_added(
    db: AsyncSession, to: str, name: str | None, provider: str, account: str, when: datetime
) -> None:
    """A sign-in provider was linked to the account: by its owner from the
    account page, or by signing in with a provider address matching theirs."""
    app = settings.PUBLIC_APP_URL.rstrip("/")
    at = when.astimezone(UTC)
    txt, htm = render(
        f"{provider} sign-in was added",
        [
            _hello(name),
            f"{provider} sign-in ({account}) was added to your {PRODUCT} account on "
            f"{at.day} {at:%b %Y} at {at:%H:%M} UTC. You can now sign in with it.",
            "If this wasn't you, remove it under Your account › Sign-in methods and reset "
            "your password.",
        ],
        ("Review sign-in methods", f"{app}/settings"),
    )
    await queue(
        db, to, "sign_in_added", f"{provider} sign-in was added to your {PRODUCT} account", txt, htm
    )
