"""Regression tests for the 2026-12-01 bug sweep.

Each test pins one defect found by reading the code and reproducing it:
non-ASCII Basic-Auth credentials crashing the middleware, a PubMed error
payload being cached as "no results", one malformed record discarding a whole
efetch batch, retry behaviour against NCBI (429 / permanent 4xx), an
unbounded search query, a health check that sat behind the password, the
summariser having no request timeout, and run.py's `.env` handling.
"""
import ast
import base64
import re
from datetime import date
from pathlib import Path

import pytest
import requests
from fastapi.testclient import TestClient

from app.evidence import pubmed_client
from app.evidence.parser import parse_efetch_xml
from app.evidence.pubmed_client import PubMedClient, parse_esearch_json
from app.main import create_app
from app.pipeline import run_search
from app.store import Store
from app.summarizer import Summarizer

from tests.test_api import FakePubMed
from tests.test_summarizer import FakeGemini, _payload

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "h.db")
    yield s
    s.close()


# ------------------------------------------------------------------ auth

def _basic_raw(raw: bytes) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(raw).decode()}


def test_non_ascii_credentials_get_401_not_a_server_error(store, monkeypatch):
    """secrets.compare_digest raises TypeError on non-ASCII str, which used
    to escape the middleware as a 500 for any such login attempt."""
    monkeypatch.setenv("APP_USERNAME", "pt")
    monkeypatch.setenv("APP_PASSWORD", "secret123")
    client = TestClient(
        create_app(store=store, pubmed=FakePubMed(),
                   summarizer=Summarizer(store, client=None)),
        raise_server_exceptions=True,
    )
    resp = client.get("/api/status", headers=_basic_raw("pé:sécret".encode("utf-8")))
    assert resp.status_code == 401


def test_non_ascii_configured_password_still_works(store, monkeypatch):
    monkeypatch.setenv("APP_USERNAME", "pt")
    monkeypatch.setenv("APP_PASSWORD", "סיסמה123")
    client = TestClient(
        create_app(store=store, pubmed=FakePubMed(),
                   summarizer=Summarizer(store, client=None))
    )
    ok = client.get("/api/status", headers=_basic_raw("pt:סיסמה123".encode("utf-8")))
    assert ok.status_code == 200


def test_healthz_is_reachable_without_credentials(store, monkeypatch):
    """Render's health check cannot send credentials; behind the password it
    would see 401 and fail every deploy. /healthz exposes nothing."""
    monkeypatch.setenv("APP_USERNAME", "pt")
    monkeypatch.setenv("APP_PASSWORD", "secret123")
    client = TestClient(
        create_app(store=store, pubmed=FakePubMed(),
                   summarizer=Summarizer(store, client=None))
    )
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    # ...and everything else is still locked.
    assert client.get("/api/status").status_code == 401
    assert client.get("/api/feed").status_code == 401


def test_render_health_check_points_at_the_open_endpoint():
    text = (ROOT / "render.yaml").read_text(encoding="utf-8")
    assert re.search(r"healthCheckPath:\s*/healthz\b", text)


# ------------------------------------------------------------------ parser

def _efetch(pubdate_xml: str, pmid: str = "1") -> str:
    return f"""<PubmedArticleSet><PubmedArticle><MedlineCitation>
<PMID>{pmid}</PMID><Article><Journal><JournalIssue>{pubdate_xml}</JournalIssue>
<Title>J</Title></Journal><ArticleTitle>T{pmid}</ArticleTitle>
<PublicationTypeList><PublicationType>Randomized Controlled Trial</PublicationType>
</PublicationTypeList></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"""


@pytest.mark.parametrize("pubdate", [
    "<PubDate><Year>2024a</Year></PubDate>",
    "<PubDate><Year>2024</Year><Day>²</Day></PubDate>",
    "<PubDate><Year>٢٠٢٤</Year></PubDate>",
])
def test_malformed_publication_date_does_not_crash_the_parser(pubdate):
    articles = parse_efetch_xml(_efetch(pubdate).encode())
    assert len(articles) == 1
    assert articles[0].pmid == "1"


def test_one_bad_record_does_not_discard_the_rest_of_the_batch():
    good = _efetch("<PubDate><Year>2025</Year></PubDate>", pmid="2")
    bad = _efetch("<PubDate><Year>2024a</Year></PubDate>", pmid="1")
    merged = bad.replace("</PubmedArticleSet>", "") + good.split("<PubmedArticleSet>")[1]
    articles = parse_efetch_xml(merged.encode())
    assert {a.pmid for a in articles} == {"1", "2"}
    assert next(a for a in articles if a.pmid == "2").year == 2025


def test_malformed_xml_raises_a_clean_error_not_garbage():
    with pytest.raises(Exception):
        parse_efetch_xml(b"<PubmedArticleSet><PubmedArticle>")


# ------------------------------------------------------------------ esearch

@pytest.mark.parametrize("payload", [
    {"error": "API rate limit exceeded", "count": "4", "limit": "3"},
    {"esearchresult": {"ERROR": "Invalid db name specified: pubmed2"}},
])
def test_ncbi_error_payload_is_an_error_not_an_empty_result(payload):
    with pytest.raises(RuntimeError):
        parse_esearch_json(payload)


def test_an_ncbi_error_payload_is_never_cached_as_no_results(store):
    class ErrorEsearch:
        def esearch(self, query, now, **kw):
            return parse_esearch_json({"error": "API rate limit exceeded"})

        def efetch(self, pmids):
            return []

    with pytest.raises(RuntimeError):
        run_search(ErrorEsearch(), store, "knee pain", now=date(2026, 7, 18))
    # Nothing was saved, so the next request asks PubMed again.
    from app.pipeline import _query_key
    assert store.get_search(_query_key("knee pain", date(2026, 7, 18)), 12) is None


# ------------------------------------------------------------------ retries

class _Resp:
    def __init__(self, status, headers=None, body=None):
        self.status_code = status
        self.headers = headers or {}
        self._body = body or {}
        self.content = b""

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests.HTTPError(f"{self.status_code} error")
            err.response = self
            raise err

    def json(self):
        return self._body


class _Session:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def get(self, url, params=None, timeout=None):
        self.calls += 1
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _client_with(responses, monkeypatch):
    sleeps = []
    monkeypatch.setattr(pubmed_client.time, "sleep", lambda s: sleeps.append(s))
    client = PubMedClient(tool="pt-evidence")
    client.session = _Session(responses)
    return client, sleeps


def test_a_permanent_4xx_is_not_retried(monkeypatch):
    client, sleeps = _client_with([_Resp(400)], monkeypatch)
    with pytest.raises(RuntimeError):
        client._get("esearch.fcgi", {})
    assert client.session.calls == 1
    assert sleeps == []


def test_429_honours_retry_after_then_succeeds(monkeypatch):
    client, sleeps = _client_with(
        [_Resp(429, {"Retry-After": "3"}), _Resp(200, body={"ok": 1})], monkeypatch
    )
    assert client._get("esearch.fcgi", {}).json() == {"ok": 1}
    assert sleeps == [3.0]


def test_retry_after_is_capped_so_a_request_cannot_hang_for_minutes(monkeypatch):
    client, sleeps = _client_with(
        [_Resp(429, {"Retry-After": "3600"}), _Resp(200)], monkeypatch
    )
    client._get("esearch.fcgi", {})
    assert sleeps and max(sleeps) <= pubmed_client.MAX_RETRY_WAIT


def test_no_pointless_sleep_after_the_final_failed_attempt(monkeypatch):
    client, sleeps = _client_with([_Resp(503)] * 3, monkeypatch)
    with pytest.raises(RuntimeError):
        client._get("esearch.fcgi", {})
    assert client.session.calls == 3
    assert len(sleeps) == 2


def test_network_errors_are_still_retried(monkeypatch):
    client, sleeps = _client_with(
        [requests.ConnectionError("boom"), _Resp(200)], monkeypatch
    )
    assert client._get("esearch.fcgi", {}).status_code == 200


# ------------------------------------------------------------------ input

def test_overlong_search_query_is_rejected_before_calling_pubmed(store):
    pubmed = FakePubMed(fail=True)  # would 502 if it were ever reached
    client = TestClient(create_app(store=store, pubmed=pubmed,
                                   summarizer=Summarizer(store, client=None)))
    assert client.get("/api/search", params={"q": "x" * 5000}).status_code == 422
    assert client.get("/api/protocol", params={"q": "x" * 5000}).status_code == 422
    assert client.get(
        "/api/protocol/figure", params={"q": "x" * 5000, "method": "m"}
    ).status_code == 422


def test_normal_hebrew_and_english_queries_are_still_accepted(store):
    client = TestClient(create_app(store=store, pubmed=FakePubMed(),
                                   summarizer=Summarizer(store, client=None)))
    assert client.get("/api/search", params={"q": "כאב גב תחתון"}).status_code == 200
    assert client.get("/api/search", params={"q": "low back pain"}).status_code == 200


# ------------------------------------------------------------------ summariser

def test_summariser_requests_carry_a_timeout(store):
    """The SDK sets no timeout of its own; one hung Gemini call would hold the
    request (and a worker thread) open indefinitely."""
    from app.store import Store  # noqa: F401
    from tests.test_summarizer import _article  # type: ignore

    client = FakeGemini(_payload())
    Summarizer(store, client=client, retry_delays=()).summarize(
        _article(), "Randomized Controlled Trial"
    )
    http_options = client.calls[0]["config"].http_options
    assert http_options is not None and http_options.timeout


# ------------------------------------------------------------------ run.py

def _run_source() -> str:
    return (ROOT / "run.py").read_text(encoding="utf-8")


def _load_dotenv_from_run():
    tree = ast.parse(_run_source())
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "load_dotenv")
    ns = {"os": __import__("os"), "Path": Path}
    exec(compile(ast.Module([fn], []), "run.py", "exec"), ns)
    return ns["load_dotenv"]


def test_dotenv_with_a_utf8_bom_still_loads_the_first_key(tmp_path, monkeypatch):
    """Windows Notepad saves UTF-8 with a BOM, which silently renamed the
    first key to '\\ufeffGEMINI_API_KEY' so AI was off with no error."""
    env = tmp_path / ".env"
    env.write_bytes("﻿PT_TEST_FIRST_KEY=abc\nPT_TEST_SECOND=def\n".encode("utf-8"))
    monkeypatch.delenv("PT_TEST_FIRST_KEY", raising=False)
    monkeypatch.delenv("PT_TEST_SECOND", raising=False)
    _load_dotenv_from_run()(env)
    import os
    assert os.environ.get("PT_TEST_FIRST_KEY") == "abc"
    assert os.environ.get("PT_TEST_SECOND") == "def"
    monkeypatch.delenv("PT_TEST_FIRST_KEY", raising=False)
    monkeypatch.delenv("PT_TEST_SECOND", raising=False)


def test_no_personal_email_is_hardcoded_as_the_ncbi_contact():
    """run.py used to default PT_EVIDENCE_EMAIL to a real personal address,
    sent to NCBI on every request and committed to the repo."""
    source = _run_source()
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", source.replace("PT_EVIDENCE_EMAIL", ""))
