"""Search + feed orchestration: client -> parser -> dedup -> validator -> store.

Both entry points enforce the PRD pipeline order: retrieval establishes what
exists, validation establishes what is eligible, and only eligible records
are stored or returned. The cache path can only ever replay records that
already passed validation, because nothing else is written to the store.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from .evidence.models import Article
from .evidence.relevance import clinical_relevance, rehab_relevance_score
from .evidence.validator import EVIDENCE_RANK, validate_batch
from .store import Store

SEARCH_CACHE_TTL_HOURS = 12
SEARCH_RETMAX = 30
FEED_WINDOW_DAYS = 180
FEED_RETMAX = 40

# Rule F (PRD §3.3): re-check cached articles for retraction/correction
# status periodically rather than only at first ingestion. The PRD does not
# mandate an exact cadence; 7 days balances staleness risk against NCBI load
# for a single-user app whose feed already auto-refreshes roughly daily.
REVALIDATION_INTERVAL_DAYS = 7
REVALIDATION_BATCH_SIZE = 25

# Feed categories (PRD §3.1): curated concept vocabularies, AND-ed with the
# PT/rehabilitation relevance clause by build_search_term inside the client.
CATEGORIES: dict[str, dict] = {
    "orthopedics": {
        "label": "Orthopedics",
        "query": (
            '("low back pain" OR "neck pain" OR osteoarthritis OR tendinopathy'
            ' OR "sports injury" OR "anterior cruciate ligament"'
            ' OR "rotator cuff" OR "shoulder pain"'
            ' OR "postoperative rehabilitation" OR "musculoskeletal pain"'
            ' OR "therapeutic exercise")'
        ),
    },
    "pelvic_floor": {
        "label": "Pelvic Floor",
        "query": (
            '("pelvic floor" OR "urinary incontinence" OR "pelvic organ prolapse"'
            ' OR "pelvic pain" OR dyspareunia OR "postpartum rehabilitation"'
            ' OR "pelvic girdle pain" OR "pelvic floor muscle training"'
            ' OR prostatectomy)'
        ),
    },
}


@dataclass
class SearchResult:
    articles: list[tuple[Article, str]] = field(default_factory=list)
    from_cache: bool = False


def _query_key(query: str, now: date) -> str:
    normalized = re.sub(r"\s+", " ", query.strip().lower())
    return hashlib.sha256(f"{normalized}|{now.isoformat()}".encode()).hexdigest()


def _rank(
    pairs: list[tuple[Article, str]], query: str | None = None
) -> list[tuple[Article, str]]:
    """PRD ranking order (§2.3 search / §3.1 feed): (query) clinical
    relevance, evidence hierarchy, recency, rehab relevance. Four stable
    sorts applied lowest-priority first so the last sort sets the primary
    order (mirrors `Store.get_feed`, which ranks the same way for the feed
    read path)."""
    ranked = sorted(pairs, key=lambda t: -rehab_relevance_score(t[0]))
    ranked.sort(key=lambda t: t[0].pub_date, reverse=True)
    ranked.sort(key=lambda t: EVIDENCE_RANK.get(t[1], 99))
    ranked.sort(key=lambda t: -clinical_relevance(t[0], query))
    return ranked


def run_search(
    client,
    store: Store,
    query: str,
    now: date | None = None,
    retmax: int = SEARCH_RETMAX,
    cache_ttl_hours: float = SEARCH_CACHE_TTL_HOURS,
) -> SearchResult:
    now = now or date.today()
    key = _query_key(query, now)

    cached_pmids = store.get_search(key, max_age_hours=cache_ttl_hours)
    if cached_pmids is not None:
        return SearchResult(articles=store.get_articles(cached_pmids), from_cache=True)

    pmids = client.esearch(query, now=now, retmax=retmax)
    raw = client.efetch(pmids) if pmids else []
    eligible = [
        (a, r.evidence_class) for a, r in validate_batch(raw, now=now) if r.eligible
    ]
    ranked = _rank(eligible, query=query)

    store.upsert_articles(ranked)
    store.save_search(key, [a.pmid for a, _ in ranked])
    return SearchResult(articles=ranked, from_cache=False)


def refresh_feed(
    client,
    store: Store,
    now: date | None = None,
    window_days: int = FEED_WINDOW_DAYS,
    retmax: int = FEED_RETMAX,
) -> dict[str, int]:
    """Ingest recent eligible studies for every category. Idempotent: items
    already in the feed are not re-added."""
    now = now or date.today()
    counts: dict[str, int] = {}
    for slug, cfg in CATEGORIES.items():
        pmids = client.esearch(
            cfg["query"], now=now, window_days=window_days, retmax=retmax, sort="date"
        )
        raw = client.efetch(pmids) if pmids else []
        eligible = [
            (a, r.evidence_class) for a, r in validate_batch(raw, now=now) if r.eligible
        ]
        store.upsert_articles(eligible)
        counts[slug] = store.add_feed_items(slug, [a.pmid for a, _ in eligible])
    store.set_meta("last_feed_refresh", datetime.now().isoformat(timespec="seconds"))
    return counts
