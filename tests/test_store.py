"""RED-first tests for the SQLite cache layer (PRD §4.4 caching).

The store caches validated articles, feed membership, AI summaries, and
search results. It never decides eligibility — that stays in the validator.
"""
from datetime import date, datetime, timedelta

import pytest

from app.evidence.models import Article
from app.store import Store


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "test.db")
    yield s
    s.close()


def _article(pmid="1", year=2026, pub_date="2026-07-01", **kw):
    defaults = dict(
        pmid=pmid,
        title=f"Study {pmid}",
        abstract="Some abstract text.",
        journal="Test Journal",
        year=year,
        pub_date=pub_date,
        publication_types=["Randomized Controlled Trial"],
        doi=f"10.1000/{pmid}",
    )
    defaults.update(kw)
    return Article(**defaults)


# ---------------------------------------------------------------- articles

def test_upsert_and_get_article_roundtrip(store):
    a = _article("101")
    store.upsert_articles([(a, "Randomized Controlled Trial")])
    got, evidence_class = store.get_article("101")
    assert got == a
    assert evidence_class == "Randomized Controlled Trial"


def test_get_article_missing_returns_none(store):
    assert store.get_article("nope") is None


def test_upsert_overwrites_existing(store):
    store.upsert_articles([(_article("101"), "Other Study")])
    updated = _article("101", title="Updated title")
    store.upsert_articles([(updated, "Randomized Controlled Trial")])
    got, evidence_class = store.get_article("101")
    assert got.title == "Updated title"
    assert evidence_class == "Randomized Controlled Trial"


def test_get_articles_preserves_requested_order_and_skips_missing(store):
    store.upsert_articles(
        [(_article("1"), "Other Study"), (_article("2"), "Other Study")]
    )
    results = store.get_articles(["2", "missing", "1"])
    assert [a.pmid for a, _ in results] == ["2", "1"]


# ---------------------------------------------------------------- feed

def test_feed_items_sorted_by_evidence_rank_then_recency(store):
    sr = _article("1", pub_date="2026-05-01",
                  publication_types=["Systematic Review"])
    rct_new = _article("2", pub_date="2026-07-10")
    rct_old = _article("3", pub_date="2026-06-01")
    store.upsert_articles([
        (sr, "Systematic Review / Meta-analysis"),
        (rct_new, "Randomized Controlled Trial"),
        (rct_old, "Randomized Controlled Trial"),
    ])
    store.add_feed_items("orthopedics", ["1", "2", "3"])
    feed = store.get_feed()
    # Systematic review first despite being older; then RCTs newest-first.
    assert [a.pmid for a, _, _ in feed] == ["1", "2", "3"]


def test_feed_ranks_higher_clinical_relevance_first_within_same_evidence_class(store):
    low = _article("1", pub_date="2026-07-10", title="Study 1")
    high = _article(
        "2", pub_date="2026-07-01",
        title="Physical therapy exercise for pelvic floor rehabilitation",
    )
    store.upsert_articles([
        (low, "Randomized Controlled Trial"),
        (high, "Randomized Controlled Trial"),
    ])
    store.add_feed_items("orthopedics", ["1", "2"])
    feed = store.get_feed()
    # "2" is more clinically relevant and wins despite being older.
    assert [a.pmid for a, _, _ in feed] == ["2", "1"]


def test_feed_filters_by_category(store):
    store.upsert_articles([
        (_article("1"), "Other Study"),
        (_article("2"), "Other Study"),
    ])
    store.add_feed_items("orthopedics", ["1"])
    store.add_feed_items("pelvic_floor", ["2"])
    assert [a.pmid for a, _, _ in store.get_feed(category="pelvic_floor")] == ["2"]
    assert {a.pmid for a, _, _ in store.get_feed()} == {"1", "2"}


def test_feed_category_is_returned_with_each_item(store):
    store.upsert_articles([(_article("1"), "Other Study")])
    store.add_feed_items("orthopedics", ["1"])
    (_, _, category), = store.get_feed()
    assert category == "orthopedics"


def test_feed_days_window_filters_on_pub_date(store):
    now = date(2026, 7, 18)
    recent = _article("1", pub_date="2026-07-15")
    older = _article("2", pub_date="2026-05-01")
    undated = _article("3", pub_date="")
    store.upsert_articles([
        (recent, "Other Study"), (older, "Other Study"), (undated, "Other Study"),
    ])
    store.add_feed_items("orthopedics", ["1", "2", "3"])
    week = store.get_feed(days=7, now=now)
    assert [a.pmid for a, _, _ in week] == ["1"]
    everything = store.get_feed()
    assert len(everything) == 3


def test_feed_filters_by_evidence_class(store):
    store.upsert_articles([
        (_article("1"), "Systematic Review / Meta-analysis"),
        (_article("2"), "Randomized Controlled Trial"),
    ])
    store.add_feed_items("orthopedics", ["1", "2"])
    only_sr = store.get_feed(evidence_class="Systematic Review / Meta-analysis")
    assert [a.pmid for a, _, _ in only_sr] == ["1"]


def test_add_feed_items_returns_new_count_and_is_idempotent(store):
    store.upsert_articles([
        (_article("1"), "Other Study"), (_article("2"), "Other Study"),
    ])
    assert store.add_feed_items("orthopedics", ["1", "2"]) == 2
    assert store.add_feed_items("orthopedics", ["1", "2"]) == 0
    assert len(store.get_feed()) == 2


def test_upsert_articles_accepts_explicit_now_for_fetched_at(store):
    store.upsert_articles([(_article("1"), "Other Study")], now=datetime(2026, 7, 1, 9, 0, 0))
    stale = store.get_stale_article_pmids(older_than=datetime(2026, 7, 2), limit=10)
    assert stale == ["1"]


def test_get_stale_article_pmids_orders_oldest_first_and_respects_limit(store):
    store.upsert_articles([(_article("1"), "Other Study")], now=datetime(2026, 7, 1))
    store.upsert_articles([(_article("2"), "Other Study")], now=datetime(2026, 7, 5))
    store.upsert_articles([(_article("3"), "Other Study")], now=datetime(2026, 7, 10))
    stale = store.get_stale_article_pmids(older_than=datetime(2026, 7, 8), limit=10)
    assert stale == ["1", "2"]
    limited = store.get_stale_article_pmids(older_than=datetime(2026, 7, 8), limit=1)
    assert limited == ["1"]


def test_get_stale_article_pmids_excludes_recently_checked(store):
    store.upsert_articles([(_article("1"), "Other Study")], now=datetime(2026, 7, 10))
    stale = store.get_stale_article_pmids(older_than=datetime(2026, 7, 8), limit=10)
    assert stale == []


def test_remove_articles_purges_article_feed_and_summary_rows(store):
    store.upsert_articles([(_article("1"), "Other Study")])
    store.add_feed_items("orthopedics", ["1"])
    store.save_summary("1", cache_key="k", model="m", data={"a": 1})

    store.remove_articles(["1"])

    assert store.get_article("1") is None
    assert store.get_feed() == []
    assert store.get_summary("1", cache_key="k") is None


def test_remove_articles_empty_list_is_a_noop(store):
    store.upsert_articles([(_article("1"), "Other Study")])
    store.remove_articles([])
    assert store.get_article("1") is not None


# ---------------------------------------------------------------- summaries

def test_summary_roundtrip(store):
    data = {"clinical_question": "Does X help Y?", "takeaway": "Maybe."}
    store.save_summary("101", cache_key="k1", model="test-model", data=data)
    assert store.get_summary("101", cache_key="k1") == data


def test_summary_stale_cache_key_returns_none(store):
    store.save_summary("101", cache_key="k1", model="m", data={"a": 1})
    assert store.get_summary("101", cache_key="other") is None


def test_summary_missing_returns_none(store):
    assert store.get_summary("nope", cache_key="k") is None


# ---------------------------------------------------------------- search cache

def test_search_cache_roundtrip_within_ttl(store):
    now = datetime(2026, 7, 18, 12, 0, 0)
    store.save_search("q1", ["1", "2", "3"], now=now)
    assert store.get_search("q1", max_age_hours=12, now=now + timedelta(hours=1)) == [
        "1", "2", "3",
    ]


def test_search_cache_expires_after_ttl(store):
    now = datetime(2026, 7, 18, 12, 0, 0)
    store.save_search("q1", ["1"], now=now)
    assert store.get_search("q1", max_age_hours=12, now=now + timedelta(hours=13)) is None


def test_search_cache_miss_returns_none(store):
    assert store.get_search("unknown", max_age_hours=12) is None


# ---------------------------------------------------------------- meta

def test_meta_roundtrip_and_default(store):
    assert store.get_meta("last_refresh") is None
    store.set_meta("last_refresh", "2026-07-18T10:00:00")
    assert store.get_meta("last_refresh") == "2026-07-18T10:00:00"


def test_store_persists_across_reopen(tmp_path):
    path = tmp_path / "p.db"
    s1 = Store(path)
    s1.upsert_articles([(_article("7"), "Other Study")])
    s1.close()
    s2 = Store(path)
    got, _ = s2.get_article("7")
    assert got.pmid == "7"
    s2.close()
