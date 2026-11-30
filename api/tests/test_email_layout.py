"""The API's emails share the calm layout (email_layout), escape what they
show, and point at pages that exist."""

from datetime import UTC, datetime

from app.services import account_emails, digest, email_layout, reports

EVIL = '<script>alert(1)</script>"&'


def _shared(page: str) -> None:
    assert page.startswith("<!doctype html>")
    assert "prefers-color-scheme:dark" in page and 'class="card"' in page
    # The old violet/indigo brand and electric palette are gone.
    for old in ("#4f46e5", "#7c3aed", "#0f172a", "#f1f5f9"):
        assert old not in page


def test_account_email_escapes_and_keeps_its_link():
    txt, page = account_emails.render(
        "Join <b>Acme</b>",
        ["Hi,", f"{EVIL} invited you."],
        ("Accept", "https://x/invite?token=a&b"),
    )
    _shared(page)
    assert "<script>alert(1)" not in page and "&lt;script&gt;" in page
    assert "<b>Acme</b>" not in page and "Join &lt;b&gt;Acme&lt;/b&gt;" in page
    assert page.count('href="https://x/invite?token=a&amp;b"') == 2  # button and fallback
    assert "Accept: https://x/invite?token=a&b" in txt
    # The preview line is the message, not the greeting.
    assert (
        "&lt;script&gt;alert(1)&lt;/script&gt;&quot;&amp; invited you." in page.split("<table")[0]
    )


def test_digest_lists_problems_escaped():
    now = datetime(2026, 11, 30, tzinfo=UTC)
    d = digest.Digest(
        start=now.replace(day=29),
        end=now,
        opened=3,
        critical=1,
        open_now=[f"Disk full on {EVIL}"],
        open_count=4,
        silent=["db-1"],
        noisy=[("CPU <high>", 5, "Raise the threshold")],
        slos=[("API", 98.5, 99.9, "breached")],
        failed_deliveries=2,
        servers=1,
    )
    page = digest.render_html(d, "Acme & Co", "https://x/overview")
    _shared(page)
    assert "<script>" not in page and "Acme &amp; Co · 1 server ·" in page
    for want in (
        "4 open",
        "Open now (4)",
        "…and 3 more",
        "Not reporting",
        "CPU &lt;high&gt;",
        "Breached",
    ):
        assert want in page, want
    assert "2 alert(s) couldn&#x27;t be delivered" in page
    assert "/reports" in page and "Daily digest" in page


def test_report_tables_colour_only_the_status():
    now = datetime(2026, 11, 1, tzinfo=UTC)
    s = reports.Summary(
        start=now,
        end=now.replace(day=30),
        hosts=[
            reports.HostReport("h", EVIL, 99.95, 0, cpu_avg=12),
            reports.HostReport("g", "db", 97.0, 3),
        ],
        checks=[reports.CheckReport("c", "Shop", "http", 99.5, 210, 1)],
        incidents_total=4,
        availability=99.1,
    )
    page = reports.render_html(s, "Acme", "https://x/overview")
    _shared(page)
    assert "<script>" not in page and "Monitoring report for November 2026" in page
    assert 'class="c-ok"' in page and 'class="c-bad"' in page and 'class="c-warn"' in page
    assert "Uptime checks" in page and "210 ms" in page


def test_logo_comes_from_the_app(monkeypatch):
    monkeypatch.setattr(email_layout.settings, "PUBLIC_APP_URL", "https://app.example/")
    page = email_layout.page(title="t", body_html=email_layout.heading("Hello"))
    assert 'src="https://app.example/icons/icon-192.png"' in page
    monkeypatch.setattr(email_layout.settings, "PUBLIC_APP_URL", "")
    assert "<img" not in email_layout.page(title="t", body_html="")
