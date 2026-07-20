"""Clinical relevance scoring (PRD §1.3 Clinical Relevance KPI, §3.1 Feed
Ranking, §2.3 Clinical Search ranking).

Ranking order per the PRD is: (query/clinical) relevance -> evidence
hierarchy -> recency -> rehab relevance. This module produces the relevance
and rehab-relevance components used as sort keys in `pipeline._rank` and
`store.get_feed`. Every signal is a deterministic term-overlap check against
metadata the record already carries (title/abstract/MeSH) -- nothing here
calls an LLM, fetches anything, or can change eligibility; it only orders
already-eligible records.
"""
from __future__ import annotations

import re

from .models import Article

# PRD §1.3 "Clinical Relevance" + §3.1 feed-category concept vocabularies.
CLINICAL_TOPIC_TERMS = {
    "physical therapy", "rehabilitation", "orthopedic", "orthopaedic",
    "musculoskeletal", "conservative management", "conservative treatment",
    "low back pain", "neck pain", "osteoarthritis", "tendinopathy",
    "sports injury", "rotator cuff", "shoulder pain",
    "anterior cruciate ligament", "return to sport", "postoperative rehabilitation",
    "pelvic floor", "pelvic health", "pelvic pain", "pelvic organ prolapse",
    "urinary incontinence", "dyspareunia", "postpartum rehabilitation",
    "pelvic girdle pain", "pelvic floor muscle training", "prostatectomy",
}

# PRD §3.1/§2.3 "Rehab relevance" -- PT/rehab discipline signal specifically.
REHAB_TERMS = {
    "physical therapy", "physiotherapy", "rehabilitation",
    "exercise therapy", "physical therapy modalities", "therapeutic exercise",
}

_STOPWORDS = {
    "the", "and", "for", "with", "of", "in", "on", "a", "an", "to", "is",
    "are", "was", "were", "after", "vs", "versus",
}
_WORD_RE = re.compile(r"[a-z0-9]+")

_TOPIC_WEIGHT = 1.0
_QUERY_WEIGHT = 1.0
_MAX_TOPIC_HITS = 5


def _haystack(article: Article) -> str:
    return f"{article.title}\n{article.abstract}".lower()


def _mesh_lower(article: Article) -> set[str]:
    return {m.lower() for m in article.mesh_terms}


def _count_hits(terms: set[str], haystack: str, mesh: set[str]) -> int:
    return sum(1 for t in terms if t in haystack or t in mesh)


def _tokenize(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(text.lower()) if len(w) > 2 and w not in _STOPWORDS}


def rehab_relevance_score(article: Article) -> float:
    """PT/rehab-discipline relevance signal, bounded to [0, 1]."""
    hits = _count_hits(REHAB_TERMS, _haystack(article), _mesh_lower(article))
    return min(hits, len(REHAB_TERMS)) / len(REHAB_TERMS)


def topic_relevance_score(article: Article) -> float:
    """Ortho/MSK/pelvic-floor clinical-topic relevance signal, bounded to [0, 1]."""
    hits = _count_hits(CLINICAL_TOPIC_TERMS, _haystack(article), _mesh_lower(article))
    return min(hits, _MAX_TOPIC_HITS) / _MAX_TOPIC_HITS


def query_relevance_score(article: Article, query: str) -> float:
    """Overlap between the search query's significant terms and the
    article's title/abstract/MeSH, bounded to [0, 1]."""
    terms = _tokenize(query)
    if not terms:
        return 0.0
    haystack = _haystack(article)
    mesh = _mesh_lower(article)
    hits = sum(1 for t in terms if t in haystack or any(t in m for m in mesh))
    return hits / len(terms)


def clinical_relevance(article: Article, query: str | None = None) -> float:
    """Composite relevance score used as the primary ranking key (PRD
    §3.1/§2.3). Always includes topical relevance to the product's clinical
    domain; when a search query is present its term overlap is added so
    query-specific relevance dominates a purely topical match."""
    score = _TOPIC_WEIGHT * topic_relevance_score(article)
    if query:
        score += _QUERY_WEIGHT * query_relevance_score(article, query)
    return score
