"""Afgeschermde MAIA-docs in de autoreply (Beau 30-11-2026): alleen voor een klant van een MAIA-organisatie.

platform-backend beslist (e-mail -> actieve gebruiker -> entitlements); hier: de client stuurt het adres van de
ticketklant mee, zet de treffers vóór de KB-treffers, en valt bij elke fout terug op alleen de openbare KB.
"""
from __future__ import annotations

import app


class FakeDocs:
    def __init__(self, matches=None, error: Exception | None = None):
        self.matches = matches or []
        self.error = error
        self.calls: list[dict] = []

    def search(self, *, email: str, query: str, language: str):
        self.calls.append({"email": email, "query": query, "language": language})
        if self.error:
            raise self.error
        return self.matches


def _service(docs):
    service = app.AutoreplyService.__new__(app.AutoreplyService)
    service.platform_docs = docs
    return service


def test_maia_customer_gets_gated_pages_first():
    docs = FakeDocs([{"title": "Goedkeuren", "url": "https://docs.prudai.com/maia/goedkeuren", "section_url": "https://docs.prudai.com/maia/goedkeuren#wie", "snippet": "s", "markdown": "# Goedkeuren <b>"}])
    results = _service(docs)._gated_product_docs(customer_email="klant@maia.test", ticket_title="Wie keurt goed", customer_message="vraag", language="nl")
    assert docs.calls[0]["email"] == "klant@maia.test"
    assert [r.title for r in results] == ["Goedkeuren"]
    assert results[0].public_url.endswith("#wie")
    assert results[0].kb_id == 0 and results[0].api_url == ""
    assert "&lt;b&gt;" in results[0].body_html  # escaped, rendered as text by html_to_text
    assert app.html_to_text(results[0].body_html).startswith("# Goedkeuren <b>")


def test_customer_without_maia_gets_nothing():
    assert _service(FakeDocs([]))._gated_product_docs(customer_email="klant@leo.test", ticket_title="t", customer_message="m", language="nl") == []


def test_not_configured_or_no_address_or_error_fails_closed():
    assert _service(None)._gated_product_docs(customer_email="klant@maia.test", ticket_title="t", customer_message="m", language="nl") == []
    docs = FakeDocs([{"title": "x", "url": "https://docs.prudai.com/maia"}])
    assert _service(docs)._gated_product_docs(customer_email="", ticket_title="t", customer_message="m", language="nl") == []
    assert docs.calls == []
    assert _service(FakeDocs(error=RuntimeError("down")))._gated_product_docs(customer_email="klant@maia.test", ticket_title="t", customer_message="m", language="nl") == []


def test_client_drops_non_docs_urls(monkeypatch):
    class Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return {"success": True, "data": {"allowed": ["maia"], "matches": [
                {"title": "ok", "url": "https://docs.prudai.com/maia"},
                {"title": "evil", "url": "https://evil.example/maia"},
            ]}}

    sent = {}

    def fake_post(url, json, headers, timeout):
        sent.update(url=url, json=json, headers=headers)
        return Resp()

    monkeypatch.setattr(app.requests, "post", fake_post)
    client = app.PlatformDocsClient("https://api.example/internal/support/product-docs/search", lambda: "tok")
    out = client.search(email="klant@maia.test", query="vraag", language="nl")
    assert [m["title"] for m in out] == ["ok"]
    assert sent["headers"]["x-support-docs-token"] == "tok"
    assert PlatformDocsClientNoToken() == []


def PlatformDocsClientNoToken():
    return app.PlatformDocsClient("https://x", lambda: "").search(email="a@b.c", query="q", language="nl")
