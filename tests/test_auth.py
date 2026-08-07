"""RED-first tests for optional HTTP Basic Auth in front of the app.

The PRD deliberately puts authentication out of scope for local, single-user
use (§4.5) — but that assumption only holds on localhost. When the app is
exposed beyond localhost (a tunnel, a hosted deploy), an unauthenticated app
is reachable by anyone with the URL, including for burning the AI quota. Auth
is opt-in via APP_USERNAME/APP_PASSWORD so local development is unaffected
when they are unset.
"""
import base64

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.store import Store

from tests.test_api import FakePubMed
from tests.test_summarizer import FakeGemini, _payload


def _client(store, monkeypatch, username=None, password=None):
    if username is not None:
        monkeypatch.setenv("APP_USERNAME", username)
    else:
        monkeypatch.delenv("APP_USERNAME", raising=False)
    if password is not None:
        monkeypatch.setenv("APP_PASSWORD", password)
    else:
        monkeypatch.delenv("APP_PASSWORD", raising=False)
    from app.summarizer import Summarizer

    app = create_app(store=store, pubmed=FakePubMed(),
                     summarizer=Summarizer(store, client=FakeGemini(_payload())))
    return TestClient(app)


def _basic(username, password):
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def test_no_credentials_configured_means_no_auth_required(store, monkeypatch):
    """Local development (no env vars set) must keep working exactly as
    before — this is not a breaking change for the existing single-user
    localhost workflow."""
    client = _client(store, monkeypatch)
    resp = client.get("/api/status")
    assert resp.status_code == 200


def test_credentials_configured_blocks_unauthenticated_requests(store, monkeypatch):
    client = _client(store, monkeypatch, username="pt", password="secret123")
    resp = client.get("/api/status")
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"].lower().startswith("basic")


def test_correct_credentials_are_accepted(store, monkeypatch):
    client = _client(store, monkeypatch, username="pt", password="secret123")
    resp = client.get("/api/status", headers=_basic("pt", "secret123"))
    assert resp.status_code == 200


def test_wrong_password_is_rejected(store, monkeypatch):
    client = _client(store, monkeypatch, username="pt", password="secret123")
    resp = client.get("/api/status", headers=_basic("pt", "wrong"))
    assert resp.status_code == 401


def test_the_index_page_is_also_protected(store, monkeypatch):
    """The static shell must not leak past auth — /api/* alone isn't enough,
    since the SPA itself would otherwise still render."""
    client = _client(store, monkeypatch, username="pt", password="secret123")
    assert client.get("/").status_code == 401
    assert client.get("/", headers=_basic("pt", "secret123")).status_code == 200


def test_static_assets_are_also_protected(store, monkeypatch):
    client = _client(store, monkeypatch, username="pt", password="secret123")
    resp = client.get("/static/app.js")
    assert resp.status_code == 401
