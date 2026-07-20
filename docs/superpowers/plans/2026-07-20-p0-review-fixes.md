# P0 Review Fixes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Close the three P0 gaps from the code review — no real clinical-relevance ranking signal, evidence classification that over-buckets real study types into "Other Study", and no periodic re-check of cached articles for retractions/corrections (PRD Rule F).

**Architecture:** Add a new rule-based `app/evidence/relevance.py` module (topic/rehab/query term scoring over already-retrieved title/abstract/MeSH — no LLM, no new retrieval calls) and wire it into the two places ranking actually happens: `pipeline._rank` (search) and `store.get_feed` (feed). Broaden `validator.classify_evidence` to also read `mesh_terms`, still returning only the six existing label strings the frontend already knows about (`static/app.js` hardcodes an `EVIDENCE_RANK` mirror + a study-type filter dropdown keyed on those exact strings — inventing a new label would silently break that dropdown/pyramid glyph, which violates "keep the UI unchanged"). Add `pipeline.revalidate_cached_articles`, a bounded batch job that re-`efetch`s the longest-unchecked cached PMIDs, re-runs them through the existing `validate()` gate, and removes newly-ineligible records (e.g. now-retracted) from the store; wire it into the existing `/api/refresh` endpoint, which the frontend already auto-calls whenever the feed is stale — so "periodic" rides the existing staleness trigger instead of a new scheduler/daemon.

**Tech Stack:** Python 3.12, FastAPI, SQLite (stdlib `sqlite3`), pytest. No new dependencies.

## Global Constraints

- Do not modify `static/*.js`, `static/*.html`, `static/*.css` (UI unchanged).
- Do not modify `app/evidence/pubmed_client.py` query/window/retrieval logic (PubMed pipeline unchanged).
- Do not change `EVIDENCE_RANK` label strings or add new ones (frontend hardcodes the same 6 keys for the pyramid rail + filter dropdown).
- Validator hard-gate philosophy unchanged: a record is displayed only if `validate()` says eligible; ranking changes (relevance) are a separate, additive concern from eligibility.
- No new third-party dependencies; no scheduler/daemon process (single-user local app run via `python run.py`).
- P0 only — do not touch P1/P2 items (MeSH/synonym query expansion beyond what's needed for relevance scoring, PEDro/Cochrane integration, bookmarks, alerts, etc.).

---

## Task 1: Clinical relevance scoring module

**Files:**
- Create: `app/evidence/relevance.py`
- Test: `tests/test_relevance.py`

**Interfaces:**
- Produces: `clinical_relevance(article: Article, query: str | None = None) -> float`, `rehab_relevance_score(article: Article) -> float`, `topic_relevance_score(article: Article) -> float`, `query_relevance_score(article: Article, query: str) -> float` — all pure functions over an `Article`, no I/O, no LLM calls, no network fetches, only reading `title`/`abstract`/`mesh_terms` already on the record.

- [ ] **Step 1: Write failing tests for the scoring functions**

```python
# tests/test_relevance.py
from app.evidence.models import Article
from app.evidence.relevance import (
    clinical_relevance,
    query_relevance_score,
    rehab_relevance_score,
    topic_relevance_score,
)


def _article(title="", abstract="", mesh_terms=None, **kw):
    return Article(
        pmid="1", title=title, abstract=abstract,
        mesh_terms=mesh_terms or [], **kw,
    )


def test_topic_relevance_zero_for_unrelated_article():
    a = _article(title="Cardiac stent outcomes after myocardial infarction")
    assert topic_relevance_score(a) == 0.0


def test_topic_relevance_positive_for_ortho_terms_in_title():
    a = _article(title="Exercise therapy for knee osteoarthritis and low back pain")
    assert topic_relevance_score(a) > 0.0


def test_topic_relevance_reads_mesh_terms_too():
    a = _article(title="A study", mesh_terms=["Pelvic Floor", "Urinary Incontinence"])
    assert topic_relevance_score(a) > 0.0


def test_topic_relevance_caps_and_does_not_exceed_one():
    a = _article(
        title="low back pain neck pain osteoarthritis tendinopathy sports injury "
        "rotator cuff shoulder pain pelvic floor urinary incontinence"
    )
    assert topic_relevance_score(a) <= 1.0


def test_rehab_relevance_zero_when_no_pt_terms():
    a = _article(title="Cardiac stent outcomes")
    assert rehab_relevance_score(a) == 0.0


def test_rehab_relevance_positive_for_physical_therapy_terms():
    a = _article(title="Physical therapy and therapeutic exercise for rehabilitation")
    assert rehab_relevance_score(a) > 0.0


def test_query_relevance_zero_for_no_overlap():
    a = _article(title="Cardiac stent outcomes", abstract="Stent placement.")
    assert query_relevance_score(a, "pelvic floor muscle training") == 0.0


def test_query_relevance_positive_for_term_overlap():
    a = _article(
        title="Pelvic floor muscle training for postpartum urinary incontinence",
    )
    assert query_relevance_score(a, "pelvic floor muscle training") > 0.0


def test_query_relevance_empty_query_returns_zero():
    a = _article(title="Anything")
    assert query_relevance_score(a, "") == 0.0


def test_clinical_relevance_combines_topic_and_query():
    on_topic = _article(title="Exercise therapy for knee osteoarthritis")
    off_topic = _article(title="Cardiac stent outcomes")
    assert clinical_relevance(on_topic) > clinical_relevance(off_topic)

    query = "knee osteoarthritis exercise"
    assert clinical_relevance(on_topic, query=query) > clinical_relevance(on_topic)
```

- [ ] **Step 2: Run tests, confirm they fail with ImportError**

Run: `python -m pytest tests/test_relevance.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'app.evidence.relevance'`

- [ ] **Step 3: Implement `app/evidence/relevance.py`**

```python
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
```

- [ ] **Step 4: Run tests, confirm they pass**

Run: `python -m pytest tests/test_relevance.py -v`
Expected: PASS (11 tests)

- [ ] **Step 5: Commit**

```bash
git add app/evidence/relevance.py tests/test_relevance.py
git commit -m "feat: add clinical relevance scoring module"
```

---

## Task 2: Wire relevance into search ranking (`pipeline.py`)

**Files:**
- Modify: `app/pipeline.py:60-90` (`_rank`, `run_search`)
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `relevance.clinical_relevance(article, query)`, `relevance.rehab_relevance_score(article)` from Task 1.
- Produces: `_rank(pairs, query=None)` — same return shape as before (`list[tuple[Article, str]]`), now ordered by clinical relevance first, evidence hierarchy second, recency third, rehab relevance fourth.

- [ ] **Step 1: Write failing test — relevance breaks ties within the same evidence class**

Add to `tests/test_pipeline.py` (after `test_search_returns_only_eligible_ranked_by_evidence_class`):

```python
def test_search_ranks_higher_clinical_relevance_first_within_same_evidence_class(store):
    low = _article("1", ["Randomized Controlled Trial"], title="Cardiac stent outcomes")
    high = _article(
        "2", ["Randomized Controlled Trial"],
        title="Physical therapy exercise for knee osteoarthritis rehabilitation",
    )
    client = FakeClient(pages=[["1", "2"]], articles=[low, high])
    result = run_search(client, store, "knee osteoarthritis exercise", now=NOW)
    assert [a.pmid for a, _ in result.articles] == ["2", "1"]
```

- [ ] **Step 2: Run test, confirm it fails**

Run: `python -m pytest tests/test_pipeline.py::test_search_ranks_higher_clinical_relevance_first_within_same_evidence_class -v`
Expected: FAIL — order is `["1", "2"]` (arrival order), not `["2", "1"]`.

- [ ] **Step 3: Update `app/pipeline.py`**

Add the import (with the other relative imports near the top):

```python
from .evidence.relevance import clinical_relevance, rehab_relevance_score
```

Replace `_rank` and the `run_search` call site:

```python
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
```

In `run_search`, change the ranking call:

```python
    ranked = _rank(eligible, query=query)
```

- [ ] **Step 4: Run the new test and the full pipeline suite**

Run: `python -m pytest tests/test_pipeline.py -v`
Expected: PASS — all tests including the new one and the pre-existing `test_search_returns_only_eligible_ranked_by_evidence_class` (unaffected: both its fixture articles score 0 relevance, so evidence-hierarchy tie-break is unchanged).

- [ ] **Step 5: Commit**

```bash
git add app/pipeline.py tests/test_pipeline.py
git commit -m "feat: rank search results by clinical relevance before evidence hierarchy"
```

---

## Task 3: Wire relevance into feed ranking (`store.py`)

**Files:**
- Modify: `app/store.py:1-18` (imports), `app/store.py:113-142` (`get_feed`)
- Test: `tests/test_store.py`

**Interfaces:**
- Consumes: `relevance.clinical_relevance(article)`, `relevance.rehab_relevance_score(article)` from Task 1.
- Note: `main.py`'s `/api/feed` calls `store.get_feed()` directly — `pipeline._rank` (Task 2) is never invoked for the feed, only for search, so this is a separate wiring point and both are required for the P0 fix to reach the UI.

- [ ] **Step 1: Write failing test**

Add to `tests/test_store.py` (after `test_feed_items_sorted_by_evidence_rank_then_recency`):

```python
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
```

- [ ] **Step 2: Run test, confirm it fails**

Run: `python -m pytest tests/test_store.py::test_feed_ranks_higher_clinical_relevance_first_within_same_evidence_class -v`
Expected: FAIL — order is `["1", "2"]` (recency-only tie-break), not `["2", "1"]`.

- [ ] **Step 3: Update `app/store.py`**

Add the import next to the existing validator import:

```python
from .evidence.relevance import clinical_relevance, rehab_relevance_score
from .evidence.validator import EVIDENCE_RANK
```

In `get_feed`, replace the two-sort block:

```python
        items = [(Article(**json.loads(d)), ec, cat) for d, ec, cat in rows]
        # PRD ranking order (§3.1): clinical relevance, evidence hierarchy,
        # recency, rehab relevance. Stable sorts, lowest priority first.
        items.sort(key=lambda t: -rehab_relevance_score(t[0]))
        items.sort(key=lambda t: t[0].pub_date, reverse=True)
        items.sort(key=lambda t: EVIDENCE_RANK.get(t[1], 99))
        items.sort(key=lambda t: -clinical_relevance(t[0]))
        return items
```

- [ ] **Step 4: Run the new test and the full store suite**

Run: `python -m pytest tests/test_store.py -v`
Expected: PASS — all tests including `test_feed_items_sorted_by_evidence_rank_then_recency` (unaffected: its fixture titles/abstracts score 0 relevance).

- [ ] **Step 5: Commit**

```bash
git add app/store.py tests/test_store.py
git commit -m "feat: rank feed results by clinical relevance before evidence hierarchy"
```

---

## Task 4: Broaden evidence classification (cohort/observational + trial variants)

**Files:**
- Modify: `app/evidence/validator.py:38-76` (`_CLASS_RULES`, `classify_evidence`, call site in `validate`)
- Test: `tests/test_validator.py`

**Interfaces:**
- Produces: `classify_evidence(publication_types: list[str], mesh_terms: list[str] | None = None) -> str` (signature change: new optional second param). Still returns only the existing 6 labels — no new label strings (the frontend hardcodes the same set; see plan header).
- Consumes: nothing new — reads `Article.mesh_terms`, which the parser already populates (see `app/evidence/parser.py:161-168`).

- [ ] **Step 1: Write failing tests**

Add to `tests/test_validator.py` (after `test_classifies_bare_journal_article_as_other_study_and_keeps_it`):

```python
def test_classifies_cohort_study_by_mesh_prospective_studies():
    result = validate(
        make_article(publication_types=["Journal Article"], mesh_terms=["Prospective Studies"]),
        now=NOW,
    )
    assert result.evidence_class == "Cohort Study"
    assert result.eligible is True


def test_classifies_cohort_study_by_mesh_cohort_studies_term():
    result = validate(
        make_article(publication_types=["Journal Article"], mesh_terms=["Cohort Studies"]),
        now=NOW,
    )
    assert result.evidence_class == "Cohort Study"


def test_classifies_cohort_study_by_mesh_retrospective_studies():
    result = validate(
        make_article(publication_types=["Journal Article"], mesh_terms=["Retrospective Studies"]),
        now=NOW,
    )
    assert result.evidence_class == "Cohort Study"


def test_classifies_pragmatic_clinical_trial_as_rct():
    result = validate(
        make_article(publication_types=["Pragmatic Clinical Trial"]), now=NOW
    )
    assert result.evidence_class == "Randomized Controlled Trial"


def test_classifies_phase_trial_as_controlled_clinical_trial():
    result = validate(
        make_article(publication_types=["Clinical Trial, Phase III"]), now=NOW
    )
    assert result.evidence_class == "Controlled Clinical Trial"


def test_rct_publication_type_wins_over_cohort_mesh_when_both_present():
    result = validate(
        make_article(
            publication_types=["Randomized Controlled Trial"],
            mesh_terms=["Prospective Studies"],
        ),
        now=NOW,
    )
    assert result.evidence_class == "Randomized Controlled Trial"


def test_case_control_mesh_is_not_mislabeled_as_cohort():
    # Different design; must stay honestly "Other Study" rather than being
    # folded into a label it doesn't support (PRD Rule G).
    result = validate(
        make_article(publication_types=["Journal Article"], mesh_terms=["Case-Control Studies"]),
        now=NOW,
    )
    assert result.evidence_class == "Other Study"
```

- [ ] **Step 2: Run tests, confirm they fail**

Run: `python -m pytest tests/test_validator.py -v -k "cohort_study or pragmatic or phase_trial or wins_over or case_control"`
Expected: FAIL — e.g. `test_classifies_cohort_study_by_mesh_prospective_studies` gets `"Other Study"` not `"Cohort Study"`; `test_classifies_pragmatic_clinical_trial_as_rct` gets `"Other Study"` not `"Randomized Controlled Trial"`.

- [ ] **Step 3: Update `app/evidence/validator.py`**

Replace `_CLASS_RULES` and `classify_evidence`:

```python
# Rule G — evidence classification, strongest first. Each entry is
# (label, publication-type triggers, MeSH triggers). Cohort/observational
# designs are usually signalled via MeSH (e.g. "Prospective Studies"), not
# Publication Type, so that tier checks both.
_CLASS_RULES = [
    ("Systematic Review / Meta-analysis", {"Systematic Review", "Meta-Analysis"}, set()),
    ("Clinical Practice Guideline", {"Practice Guideline", "Guideline"}, set()),
    (
        "Randomized Controlled Trial",
        {"Randomized Controlled Trial", "Pragmatic Clinical Trial"},
        set(),
    ),
    (
        "Controlled Clinical Trial",
        {
            "Controlled Clinical Trial", "Clinical Trial",
            "Clinical Trial, Phase I", "Clinical Trial, Phase II",
            "Clinical Trial, Phase III", "Clinical Trial, Phase IV",
            "Adaptive Clinical Trial", "Equivalence Trial",
        },
        set(),
    ),
    (
        "Cohort Study",
        {"Observational Study", "Comparative Study", "Multicenter Study"},
        {"Cohort Studies", "Prospective Studies", "Retrospective Studies", "Longitudinal Studies"},
    ),
]

EVIDENCE_RANK = {
    "Systematic Review / Meta-analysis": 1,
    "Clinical Practice Guideline": 2,
    "Randomized Controlled Trial": 3,
    "Controlled Clinical Trial": 4,
    "Cohort Study": 5,
    "Other Study": 6,
    "Unknown": 99,
}


@dataclass
class ValidationResult:
    eligible: bool
    reasons: list[str] = field(default_factory=list)
    evidence_class: str = "Unknown"

    @property
    def evidence_rank(self) -> int:
        return EVIDENCE_RANK.get(self.evidence_class, 99)


def classify_evidence(
    publication_types: list[str], mesh_terms: list[str] | None = None
) -> str:
    types = set(publication_types)
    mesh = set(mesh_terms or [])
    for label, pub_triggers, mesh_triggers in _CLASS_RULES:
        if types & pub_triggers or mesh & mesh_triggers:
            return label
    if types:  # a real, non-excluded type we just don't rank higher
        return "Other Study"
    return "Unknown"
```

Update the call site inside `validate`:

```python
    evidence_class = classify_evidence(article.publication_types, article.mesh_terms)
```

- [ ] **Step 4: Run the full validator suite**

Run: `python -m pytest tests/test_validator.py -v`
Expected: PASS — all tests, including the pre-existing `test_full_pipeline_over_fixture_admits_only_sr_and_rct` (the fixture's two eligible records already classify as SR/RCT via publication type, unaffected by the new MeSH-based tier).

- [ ] **Step 5: Commit**

```bash
git add app/evidence/validator.py tests/test_validator.py
git commit -m "fix: classify cohort/observational studies and trial variants via MeSH + broader publication types"
```

---

## Task 5: Store support for periodic re-validation (staleness query + removal)

**Files:**
- Modify: `app/store.py` (`upsert_articles` gains optional `now`, add `get_stale_article_pmids`, add `remove_articles`)
- Test: `tests/test_store.py`

**Interfaces:**
- Produces: `Store.upsert_articles(records, now: datetime | None = None) -> None` (backward compatible — default unchanged), `Store.get_stale_article_pmids(older_than: datetime, limit: int) -> list[str]`, `Store.remove_articles(pmids: list[str]) -> None`.

- [ ] **Step 1: Write failing tests**

Add to `tests/test_store.py`:

```python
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
```

- [ ] **Step 2: Run tests, confirm they fail**

Run: `python -m pytest tests/test_store.py -v -k "stale or remove_articles or explicit_now"`
Expected: FAIL — `TypeError: upsert_articles() got an unexpected keyword argument 'now'` / `AttributeError: 'Store' object has no attribute 'get_stale_article_pmids'` / `'remove_articles'`.

- [ ] **Step 3: Update `app/store.py`**

Replace `upsert_articles`:

```python
    def upsert_articles(
        self, records: list[tuple[Article, str]], now: datetime | None = None
    ) -> None:
        ts = (now or datetime.now()).isoformat(timespec="seconds")
        rows = [
            (a.pmid, json.dumps(asdict(a)), evidence_class, a.pub_date, ts)
            for a, evidence_class in records
        ]
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO articles"
                " (pmid, data, evidence_class, pub_date, fetched_at)"
                " VALUES (?, ?, ?, ?, ?)",
                rows,
            )
            self._conn.commit()
```

Add two new methods after `get_articles` (still under the `# articles` section):

```python
    def get_stale_article_pmids(self, older_than: datetime, limit: int) -> list[str]:
        """PMIDs whose cached data was last written before `older_than`,
        oldest first (Rule F periodic re-validation candidates)."""
        cutoff = older_than.isoformat(timespec="seconds")
        with self._lock:
            rows = self._conn.execute(
                "SELECT pmid FROM articles WHERE fetched_at < ?"
                " ORDER BY fetched_at ASC LIMIT ?",
                (cutoff, limit),
            ).fetchall()
        return [r[0] for r in rows]

    def remove_articles(self, pmids: list[str]) -> None:
        """Purge a record and everything keyed on it (Rule F: a record that
        re-validation finds ineligible, e.g. now-retracted, must not be
        displayed)."""
        if not pmids:
            return
        placeholders = ",".join("?" * len(pmids))
        with self._lock:
            self._conn.execute(
                f"DELETE FROM articles WHERE pmid IN ({placeholders})", pmids
            )
            self._conn.execute(
                f"DELETE FROM feed_items WHERE pmid IN ({placeholders})", pmids
            )
            self._conn.execute(
                f"DELETE FROM summaries WHERE pmid IN ({placeholders})", pmids
            )
            self._conn.commit()
```

- [ ] **Step 4: Run the full store suite**

Run: `python -m pytest tests/test_store.py -v`
Expected: PASS — all tests.

- [ ] **Step 5: Commit**

```bash
git add app/store.py tests/test_store.py
git commit -m "feat: add store support for periodic article re-validation (staleness query + removal)"
```

---

## Task 6: Periodic re-validation pipeline function

**Files:**
- Modify: `app/pipeline.py` (constants + new `revalidate_cached_articles`)
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Consumes: `Store.get_stale_article_pmids`, `Store.remove_articles`, `Store.upsert_articles(records, now=...)` (Task 5); `validator.validate_batch` (existing); a `client` duck-typed with `.efetch(pmids) -> list[Article]` (existing `FakeClient`/`PubMedClient` shape — no new client method).
- Produces: `revalidate_cached_articles(client, store, now=None, stale_after_days=REVALIDATION_INTERVAL_DAYS, batch_size=REVALIDATION_BATCH_SIZE) -> dict[str, int]` returning `{"checked": int, "removed": int}`.

- [ ] **Step 1: Write failing tests**

Add to `tests/test_pipeline.py`:

```python
from datetime import datetime

from app.pipeline import revalidate_cached_articles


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
```

- [ ] **Step 2: Run tests, confirm they fail**

Run: `python -m pytest tests/test_pipeline.py -v -k revalidate`
Expected: FAIL — `ImportError: cannot import name 'revalidate_cached_articles' from 'app.pipeline'`.

- [ ] **Step 3: Update `app/pipeline.py`**

Add constants near the top (with `SEARCH_CACHE_TTL_HOURS` etc.):

```python
# Rule F (PRD §3.3): re-check cached articles for retraction/correction
# status periodically rather than only at first ingestion. The PRD does not
# mandate an exact cadence; 7 days balances staleness risk against NCBI load
# for a single-user app whose feed already auto-refreshes roughly daily.
REVALIDATION_INTERVAL_DAYS = 7
REVALIDATION_BATCH_SIZE = 25
```

Add the import:

```python
from .evidence.validator import EVIDENCE_RANK, validate_batch
```

(already present — no change needed there since `validate_batch` is already imported.)

Add the function at the end of the file:

```python
def revalidate_cached_articles(
    client,
    store: Store,
    now: date | None = None,
    stale_after_days: int = REVALIDATION_INTERVAL_DAYS,
    batch_size: int = REVALIDATION_BATCH_SIZE,
) -> dict[str, int]:
    """Rule F periodic re-check: re-fetch a bounded batch of the
    longest-unchecked cached articles and re-run them through the same
    validator used at ingestion. Records that are no longer eligible (e.g.
    now retracted) are purged from the cache/feed; a PubMed retrieval
    failure leaves the cache untouched so a transient outage never drops
    valid records (PRD §4.4)."""
    now = now or date.today()
    checked_at = datetime.combine(now, datetime.min.time())
    cutoff = checked_at - timedelta(days=stale_after_days)
    pmids = store.get_stale_article_pmids(older_than=cutoff, limit=batch_size)
    if not pmids:
        return {"checked": 0, "removed": 0}

    try:
        fresh = client.efetch(pmids)
    except Exception:
        return {"checked": 0, "removed": 0}

    results = validate_batch(fresh, now=now)
    still_eligible = [(a, r.evidence_class) for a, r in results if r.eligible]
    now_ineligible = [a.pmid for a, r in results if not r.eligible]

    if still_eligible:
        store.upsert_articles(still_eligible, now=checked_at)
    if now_ineligible:
        store.remove_articles(now_ineligible)

    return {"checked": len(pmids), "removed": len(now_ineligible)}
```

`timedelta` is already imported in `pipeline.py` (`from datetime import date, datetime`) — add `timedelta` to that import line:

```python
from datetime import date, datetime, timedelta
```

- [ ] **Step 4: Run the full pipeline suite**

Run: `python -m pytest tests/test_pipeline.py -v`
Expected: PASS — all tests.

- [ ] **Step 5: Commit**

```bash
git add app/pipeline.py tests/test_pipeline.py
git commit -m "feat: periodic re-validation of cached articles for retractions/corrections"
```

---

## Task 7: Wire re-validation into `/api/refresh`

**Files:**
- Modify: `app/main.py:17` (import), `app/main.py:90-99` (`refresh` endpoint)
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `pipeline.revalidate_cached_articles` (Task 6).
- Produces: `/api/refresh` response gains a `"revalidation"` key: `{"new": {...}, "revalidation": {"checked": int, "removed": int}, "last_refresh": str | None}`. The existing `"new"` dict is untouched (still category-slug -> int only) — the frontend sums `Object.values(result.new)` for its "N new studies added" toast, so `revalidation` must stay a sibling key, never merged into `new`.

- [ ] **Step 1: Write failing test**

Add to `tests/test_api.py`:

```python
def test_refresh_response_includes_revalidation_stats(store):
    pubmed = FakePubMed(pages=[["1"], ["2"]], articles=[_article("1"), _article("2")])
    resp = _client(store, pubmed=pubmed).post("/api/refresh")
    body = resp.json()
    assert body["revalidation"] == {"checked": 0, "removed": 0}
    # "new" must stay category-slug -> int only (frontend sums these).
    assert body["new"] == {"orthopedics": 1, "pelvic_floor": 1}
```

- [ ] **Step 2: Run test, confirm it fails**

Run: `python -m pytest tests/test_api.py::test_refresh_response_includes_revalidation_stats -v`
Expected: FAIL — `KeyError: 'revalidation'`.

- [ ] **Step 3: Update `app/main.py`**

Change the import:

```python
from .pipeline import CATEGORIES, refresh_feed, revalidate_cached_articles, run_search
```

Update the endpoint:

```python
    @app.post("/api/refresh")
    def refresh():
        try:
            counts = refresh_feed(pubmed, store)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"PubMed retrieval failed — feed not updated. ({exc})",
            )
        revalidation = revalidate_cached_articles(pubmed, store)
        return {
            "new": counts,
            "revalidation": revalidation,
            "last_refresh": store.get_meta("last_feed_refresh"),
        }
```

- [ ] **Step 4: Run the full API suite, then the whole project suite**

Run: `python -m pytest tests/test_api.py -v`
Expected: PASS — all tests.

Run: `python -m pytest -q`
Expected: PASS — entire suite green.

- [ ] **Step 5: Commit**

```bash
git add app/main.py tests/test_api.py
git commit -m "feat: trigger periodic article re-validation from the existing refresh endpoint"
```

---

## Task 8: Update `docs/BUILD_STATUS.md`

**Files:**
- Modify: `docs/BUILD_STATUS.md` (currently empty)

- [ ] **Step 1: Write the status doc**

Summarize (in prose, not a template) what shipped in this round: clinical relevance scoring wired into search + feed ranking, broadened evidence classification (cohort/observational via MeSH, trial variants), periodic Rule F re-validation wired into `/api/refresh`; note test count and that UI/retrieval pipeline/validation philosophy were left unchanged; note P1/P2 items explicitly out of scope for this round.

- [ ] **Step 2: Commit**

```bash
git add docs/BUILD_STATUS.md
git commit -m "docs: record P0 review-fix round in BUILD_STATUS"
```
