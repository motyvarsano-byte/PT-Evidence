"""RED-first tests for the FastAPI layer.

The app is built via create_app() with injected fakes, so these tests cover
routing, serialization, filtering, and failure handling — the pipeline logic
itself is covered in test_pipeline.py.
"""
import json

import pytest
from fastapi.testclient import TestClient

from app.evidence.models import Article
from app.main import create_app
from app.store import Store
from app.summarizer import SUMMARY_FIELDS, Summarizer

from tests.test_summarizer import FakeGemini, _payload


class FakePubMed:
    def __init__(self, pages=None, articles=None, fail=False):
        self.pages = list(pages or [])
        self.by_pmid = {a.pmid: a for a in (articles or [])}
        self.fail = fail

    def esearch(self, query, now, **kwargs):
        if self.fail:
            raise RuntimeError("NCBI esearch failed after 3 attempts")
        return self.pages.pop(0) if self.pages else []

    def efetch(self, pmids):
        if self.fail:
            raise RuntimeError("NCBI efetch failed after 3 attempts")
        return [self.by_pmid[p] for p in pmids if p in self.by_pmid]


def _article(pmid, types=("Randomized Controlled Trial",), **kw):
    defaults = dict(
        pmid=pmid,
        title=f"Study {pmid}",
        abstract="An abstract.",
        journal="Test Journal",
        year=2026,
        pub_date="2026-06-01",
        publication_types=list(types),
        doi=f"10.1000/{pmid}",
    )
    defaults.update(kw)
    return Article(**defaults)


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "api.db")
    yield s
    s.close()


def _client(store, pubmed=None, summarizer=None):
    app = create_app(
        store=store,
        pubmed=pubmed or FakePubMed(),
        summarizer=summarizer or Summarizer(store, client=None),
    )
    return TestClient(app)


# ---------------------------------------------------------------- status

def test_status_reports_ai_unavailable_without_key(store):
    resp = _client(store).get("/api/status")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ai"] == "no_api_key"
    assert {c["slug"] for c in body["categories"]} == {"orthopedics", "pelvic_floor"}


def test_status_reports_ai_ready_with_client(store):
    summarizer = Summarizer(store, client=FakeGemini(_payload()))
    resp = _client(store, summarizer=summarizer).get("/api/status")
    assert resp.json()["ai"] == "ready"


# ---------------------------------------------------------------- feed

def test_feed_empty_and_stale_before_first_refresh(store):
    body = _client(store).get("/api/feed").json()
    assert body["items"] == []
    assert body["stale"] is True
    assert body["last_refresh"] is None


def test_refresh_then_feed_returns_items_with_provenance(store):
    pubmed = FakePubMed(
        pages=[["1"], ["2"]],
        articles=[
            _article("1", types=["Systematic Review"]),
            _article("2"),
        ],
    )
    client = _client(store, pubmed=pubmed)
    resp = client.post("/api/refresh")
    assert resp.status_code == 200
    assert resp.json()["new"] == {"orthopedics": 1, "pelvic_floor": 1}

    body = client.get("/api/feed").json()
    assert body["stale"] is False
    assert body["last_refresh"] is not None
    assert len(body["items"]) == 2
    first = body["items"][0]
    assert first["evidence_class"] == "Systematic Review / Meta-analysis"
    assert first["url"] == "https://pubmed.ncbi.nlm.nih.gov/1/"
    assert first["source"] == "PubMed"
    assert first["category"] == "orthopedics"


def test_feed_category_filter(store):
    pubmed = FakePubMed(pages=[["1"], ["2"]], articles=[_article("1"), _article("2")])
    client = _client(store, pubmed=pubmed)
    client.post("/api/refresh")
    body = client.get("/api/feed?category=pelvic_floor").json()
    assert [i["pmid"] for i in body["items"]] == ["2"]


def test_refresh_response_includes_revalidation_stats(store):
    pubmed = FakePubMed(pages=[["1"], ["2"]], articles=[_article("1"), _article("2")])
    resp = _client(store, pubmed=pubmed).post("/api/refresh")
    body = resp.json()
    assert body["revalidation"] == {"checked": 0, "removed": 0}
    # "new" must stay category-slug -> int only (frontend sums these).
    assert body["new"] == {"orthopedics": 1, "pelvic_floor": 1}


def test_refresh_pubmed_failure_returns_502_not_fake_data(store):
    client = _client(store, pubmed=FakePubMed(fail=True))
    resp = client.post("/api/refresh")
    assert resp.status_code == 502
    assert "retrieval" in resp.json()["detail"].lower()


# ---------------------------------------------------------------- search

def test_search_requires_query(store):
    assert _client(store).get("/api/search").status_code == 422
    assert _client(store).get("/api/search?q=%20").status_code == 400


def test_search_returns_eligible_ranked_with_window(store):
    pubmed = FakePubMed(
        pages=[["1", "2", "3"]],
        articles=[
            _article("1"),
            _article("2", types=["Editorial"]),
            _article("3", types=["Systematic Review"]),
        ],
    )
    body = _client(store, pubmed=pubmed).get("/api/search?q=knee pain").json()
    assert [i["pmid"] for i in body["items"]] == ["3", "1"]
    assert body["count"] == 2
    assert body["window_years"] == 5
    assert body["window_start"] < body["window_end"]


def test_search_study_type_filter(store):
    pubmed = FakePubMed(
        pages=[["1", "3"]],
        articles=[_article("1"), _article("3", types=["Systematic Review"])],
    )
    client = _client(store, pubmed=pubmed)
    body = client.get(
        "/api/search",
        params={"q": "knee pain", "evidence_class": "Systematic Review / Meta-analysis"},
    ).json()
    assert [i["pmid"] for i in body["items"]] == ["3"]


def test_search_pubmed_failure_returns_502(store):
    resp = _client(store, pubmed=FakePubMed(fail=True)).get("/api/search?q=knee")
    assert resp.status_code == 502


# ---------------------------------------------------------------- article

def test_article_detail_includes_source_and_abstract(store):
    store.upsert_articles([(_article("1"), "Randomized Controlled Trial")])
    body = _client(store).get("/api/article/1").json()
    assert body["pmid"] == "1"
    assert body["doi"] == "10.1000/1"
    assert body["abstract"] == "An abstract."
    assert body["url"] == "https://pubmed.ncbi.nlm.nih.gov/1/"


def test_article_detail_404(store):
    assert _client(store).get("/api/article/none").status_code == 404


def test_feed_flags_a_correction_or_expression_of_concern(store):
    """PRD Rule F: 'Records with relevant corrections or expressions of
    concern should be flagged' — this is distinct from and weaker than
    retraction (which is an outright REJECT_RETRACTED, never reaches the
    feed). The parser already captures every CommentsCorrections RefType
    PubMed reports; it must actually reach the API for the UI to show it."""
    pubmed = FakePubMed(pages=[["1"]], articles=[
        _article("1", correction_reftypes=["ExpressionOfConcernIn"]),
    ])
    client = _client(store, pubmed=pubmed)
    client.post("/api/refresh")
    item = client.get("/api/feed").json()["items"][0]
    assert item["correction_flag"] == "ExpressionOfConcernIn"


def test_feed_does_not_flag_an_unrelated_comment(store):
    """CommentIn/CommentOn are ordinary scholarly discourse, not a correction
    or expression of concern — flagging them would train the clinician to
    ignore the flag."""
    pubmed = FakePubMed(pages=[["1"]], articles=[
        _article("1", correction_reftypes=["CommentIn"]),
    ])
    client = _client(store, pubmed=pubmed)
    client.post("/api/refresh")
    item = client.get("/api/feed").json()["items"][0]
    assert item["correction_flag"] is None


def test_article_detail_also_carries_the_correction_flag(store):
    store.upsert_articles([
        (_article("1", correction_reftypes=["ErratumIn"]), "Randomized Controlled Trial"),
    ])
    body = _client(store).get("/api/article/1").json()
    assert body["correction_flag"] == "ErratumIn"


# ---------------------------------------------------------------- summary

def test_summary_endpoint_no_key(store):
    store.upsert_articles([(_article("1"), "Randomized Controlled Trial")])
    body = _client(store).get("/api/article/1/summary").json()
    assert body["status"] == "no_api_key"


def test_summary_endpoint_ok(store):
    store.upsert_articles([(_article("1"), "Randomized Controlled Trial")])
    summarizer = Summarizer(store, client=FakeGemini(_payload()))
    body = _client(store, summarizer=summarizer).get("/api/article/1/summary").json()
    assert body["status"] == "ok"
    assert set(body["summary"]) == set(SUMMARY_FIELDS)


def test_summary_endpoint_404_for_unknown_article(store):
    assert _client(store).get("/api/article/zz/summary").status_code == 404


def test_feed_item_carries_takeaway_once_summary_cached(store):
    pubmed = FakePubMed(pages=[["1"], []], articles=[_article("1")])
    summarizer = Summarizer(store, client=FakeGemini(_payload(takeaway="Short AI takeaway.")))
    client = _client(store, pubmed=pubmed, summarizer=summarizer)
    client.post("/api/refresh")

    before = client.get("/api/feed").json()["items"][0]
    assert before["ai_takeaway"] is None

    client.get("/api/article/1/summary")
    after = client.get("/api/feed").json()["items"][0]
    assert after["ai_takeaway"] == "Short AI takeaway."


# ---------------------------------------------------------------- ui shell

def test_root_serves_the_app_shell(store):
    resp = _client(store).get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
