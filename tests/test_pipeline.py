"""RED-first tests for the search + feed orchestration pipeline.

The pipeline wires client -> parser -> dedup -> validator -> store. It must
never surface an ineligible record and never bypass the validator, even on
the cached path (only already-validated articles are ever stored).
"""
from datetime import date, datetime

import pytest

from app.evidence.models import Article
from app.pipeline import CATEGORIES, refresh_feed, revalidate_cached_articles, run_search
from app.store import Store

NOW = date(2026, 7, 18)


class FakeClient:
    """Stands in for PubMedClient: canned esearch pages + article lookup."""

    def __init__(self, pages: list[list[str]], articles: list[Article]):
        self.pages = list(pages)
        self.by_pmid = {a.pmid: a for a in articles}
        self.esearch_calls = 0
        self.efetch_calls = 0
        self.esearch_kwargs: list[dict] = []

    def esearch(self, query, now, **kwargs):
        self.esearch_calls += 1
        self.esearch_kwargs.append(kwargs)
        return self.pages.pop(0) if self.pages else []

    def efetch(self, pmids):
        self.efetch_calls += 1
        return [self.by_pmid[p] for p in pmids if p in self.by_pmid]


def _article(pmid, types, year=2026, pub_date="2026-06-01", **kw):
    defaults = dict(
        pmid=pmid,
        title=f"Study {pmid}",
        abstract="Abstract.",
        journal="J",
        year=year,
        pub_date=pub_date,
        publication_types=types,
    )
    defaults.update(kw)
    return Article(**defaults)


ARTICLES = [
    _article("1", ["Randomized Controlled Trial"]),
    _article("2", ["Editorial"]),
    _article("3", ["Systematic Review"]),
    _article("4", ["Randomized Controlled Trial"], year=2015, pub_date="2015-01-01"),
    _article("5", []),  # unknown publication type -> conservative reject
]


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


# ---------------------------------------------------------------- search

def test_search_returns_only_eligible_ranked_by_evidence_class(store):
    client = FakeClient(pages=[["1", "2", "3", "4", "5"]], articles=ARTICLES)
    result = run_search(client, store, "knee pain", now=NOW)
    # Systematic review outranks RCT even though the RCT came first by
    # relevance; editorials/out-of-window/unknown never appear.
    assert [a.pmid for a, _ in result.articles] == ["3", "1"]
    assert result.from_cache is False


def test_search_ranks_higher_clinical_relevance_first_within_same_evidence_class(store):
    low = _article("1", ["Randomized Controlled Trial"], title="Cardiac stent outcomes")
    high = _article(
        "2", ["Randomized Controlled Trial"],
        title="Physical therapy exercise for knee osteoarthritis rehabilitation",
    )
    client = FakeClient(pages=[["1", "2"]], articles=[low, high])
    result = run_search(client, store, "knee osteoarthritis exercise", now=NOW)
    assert [a.pmid for a, _ in result.articles] == ["2", "1"]


def test_search_second_call_serves_from_cache(store):
    client = FakeClient(pages=[["1", "2", "3", "4", "5"]], articles=ARTICLES)
    first = run_search(client, store, "knee pain", now=NOW)
    second = run_search(client, store, "knee pain", now=NOW)
    assert client.esearch_calls == 1
    assert second.from_cache is True
    assert [a.pmid for a, _ in second.articles] == [
        a.pmid for a, _ in first.articles
    ]


def test_search_cache_key_ignores_case_and_whitespace(store):
    client = FakeClient(pages=[["1", "2", "3", "4", "5"]], articles=ARTICLES)
    run_search(client, store, "knee pain", now=NOW)
    result = run_search(client, store, "  Knee  PAIN ", now=NOW)
    assert client.esearch_calls == 1
    assert result.from_cache is True


def test_search_no_matches_returns_empty(store):
    client = FakeClient(pages=[[]], articles=[])
    result = run_search(client, store, "no such thing", now=NOW)
    assert result.articles == []


def test_search_duplicates_are_removed(store):
    dup = _article("9", ["Randomized Controlled Trial"], title="Study 1",
                   doi="10.1000/1")
    base = _article("1", ["Randomized Controlled Trial"], doi="10.1000/1")
    client = FakeClient(pages=[["1", "9"]], articles=[base, dup])
    result = run_search(client, store, "dup query", now=NOW)
    assert [a.pmid for a, _ in result.articles] == ["1"]


# ---------------------------------------------------------------- feed

def test_categories_cover_orthopedics_and_pelvic_floor():
    assert "orthopedics" in CATEGORIES
    assert "pelvic_floor" in CATEGORIES
    for cfg in CATEGORIES.values():
        assert cfg["label"]
        assert cfg["query"]


def test_refresh_feed_ingests_eligible_per_category(store):
    ortho = [_article("10", ["Systematic Review"]), _article("2", ["Editorial"])]
    pelvic = [_article("20", ["Randomized Controlled Trial"])]
    client = FakeClient(
        pages=[["10", "2"], ["20"]], articles=ortho + pelvic
    )
    counts = refresh_feed(client, store, now=NOW)
    assert counts == {"orthopedics": 1, "pelvic_floor": 1}
    feed = store.get_feed()
    assert {a.pmid for a, _, _ in feed} == {"10", "20"}
    by_cat = {a.pmid: cat for a, _, cat in feed}
    assert by_cat == {"10": "orthopedics", "20": "pelvic_floor"}


def test_refresh_feed_second_run_adds_nothing_new(store):
    articles = [_article("10", ["Systematic Review"])]
    client = FakeClient(pages=[["10"], [], ["10"], []], articles=articles)
    refresh_feed(client, store, now=NOW)
    counts = refresh_feed(client, store, now=NOW)
    assert counts == {"orthopedics": 0, "pelvic_floor": 0}


def test_refresh_feed_records_timestamp(store):
    client = FakeClient(pages=[[], []], articles=[])
    refresh_feed(client, store, now=NOW)
    assert store.get_meta("last_feed_refresh") is not None


def test_refresh_feed_queries_by_date_with_days_window(store):
    client = FakeClient(pages=[[], []], articles=[])
    refresh_feed(client, store, now=NOW)
    for kwargs in client.esearch_kwargs:
        assert kwargs.get("sort") == "date"
        assert kwargs.get("window_days") is not None


# ---------------------------------------------------------- revalidation

def test_revalidate_removes_newly_retracted_article(store):
    old = datetime(2026, 7, 1)
    article = _article("1", ["Randomized Controlled Trial"])
    store.upsert_articles([(article, "Randomized Controlled Trial")], now=old)
    store.add_feed_items("orthopedics", ["1"])

    retracted = _article("1", ["Randomized Controlled Trial", "Retracted Publication"])
    client = FakeClient(pages=[], articles=[retracted])

    stats = revalidate_cached_articles(client, store, now=NOW, stale_after_days=7)

    assert stats == {"checked": 1, "removed": 1}
    assert store.get_article("1") is None
    assert store.get_feed() == []


def test_revalidate_keeps_still_eligible_article_and_refreshes_checked_time(store):
    old = datetime(2026, 7, 1)
    article = _article("1", ["Randomized Controlled Trial"])
    store.upsert_articles([(article, "Randomized Controlled Trial")], now=old)
    client = FakeClient(pages=[], articles=[article])

    stats = revalidate_cached_articles(client, store, now=NOW, stale_after_days=7)

    assert stats == {"checked": 1, "removed": 0}
    assert store.get_article("1") is not None
    assert store.get_stale_article_pmids(older_than=datetime(2026, 7, 17), limit=10) == []


def test_revalidate_skips_articles_checked_recently(store):
    recent = datetime(2026, 7, 15)
    article = _article("1", ["Randomized Controlled Trial"])
    store.upsert_articles([(article, "Randomized Controlled Trial")], now=recent)
    client = FakeClient(pages=[], articles=[article])

    stats = revalidate_cached_articles(client, store, now=NOW, stale_after_days=7)

    assert stats == {"checked": 0, "removed": 0}
    assert client.efetch_calls == 0


def test_revalidate_pubmed_failure_leaves_cache_untouched(store):
    old = datetime(2026, 7, 1)
    article = _article("1", ["Randomized Controlled Trial"])
    store.upsert_articles([(article, "Randomized Controlled Trial")], now=old)

    class FailingClient:
        def efetch(self, pmids):
            raise RuntimeError("NCBI efetch failed")

    stats = revalidate_cached_articles(FailingClient(), store, now=NOW, stale_after_days=7)

    assert stats == {"checked": 0, "removed": 0}
    assert store.get_article("1") is not None


def test_revalidate_respects_batch_size(store):
    old = datetime(2026, 7, 1)
    articles = [_article(str(i), ["Randomized Controlled Trial"]) for i in range(1, 4)]
    for a in articles:
        store.upsert_articles([(a, "Randomized Controlled Trial")], now=old)
    client = FakeClient(pages=[], articles=articles)

    stats = revalidate_cached_articles(client, store, now=NOW, stale_after_days=7, batch_size=2)

    assert stats == {"checked": 2, "removed": 0}
