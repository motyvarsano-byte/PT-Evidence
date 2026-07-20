"""Hard-gate validation of evidence records (PRD §3.3).

Product rule: when the system cannot establish that a record meets the
configured source/date/quality requirements, it omits the record rather than
lowering the standard. Every gate that fails is recorded, so rejections are
auditable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .models import Article

# Rule A — only these connectors may feed the evidence pipeline.
APPROVED_SOURCES = {"PubMed"}

# Rule D — publication types that disqualify a record outright.
EXCLUDED_PUBLICATION_TYPES = {
    "Editorial",
    "Letter",
    "Comment",
    "News",
    "Newspaper Article",
    "Biography",
    "Personal Narrative",
    "Autobiography",
    "Interview",
    "Congress",
    "Published Erratum",
}

# Rule F — signals that a record has been retracted.
RETRACTION_PUBLICATION_TYPES = {"Retracted Publication"}
RETRACTION_REFTYPES = {"RetractionIn"}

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


def validate(article: Article, now: date, window_years: int = 5) -> ValidationResult:
    reasons: list[str] = []

    # Rule A — approved source
    if article.source not in APPROVED_SOURCES:
        reasons.append("REJECT_SOURCE")

    # Rule B — provenance: identifier + title + citable publication info
    if not (article.pmid and article.title and article.year):
        reasons.append("REJECT_PROVENANCE")

    # Rule F — retractions
    if set(article.publication_types) & RETRACTION_PUBLICATION_TYPES or set(
        article.correction_reftypes
    ) & RETRACTION_REFTYPES:
        reasons.append("REJECT_RETRACTED")

    # Rule D — excluded content
    if set(article.publication_types) & EXCLUDED_PUBLICATION_TYPES:
        reasons.append("REJECT_EXCLUDED_TYPE")

    # Rule C/D — fail conservatively when the type is unknown
    evidence_class = classify_evidence(article.publication_types, article.mesh_terms)
    if evidence_class == "Unknown":
        reasons.append("REJECT_UNKNOWN_TYPE")

    # Five-year rolling window
    if article.year is not None and article.year < now.year - window_years:
        reasons.append("REJECT_OUT_OF_WINDOW")

    return ValidationResult(
        eligible=not reasons,
        reasons=reasons,
        evidence_class=evidence_class,
    )


_TITLE_NORM_RE = re.compile(r"[^a-z0-9]+")


def _title_key(title: str) -> str:
    return _TITLE_NORM_RE.sub(" ", title.lower()).strip()


def _dedup_keys(a: Article) -> list[str]:
    """All identifiers by which `a` could match a duplicate (Rule E cascade)."""
    keys = []
    if a.pmid:
        keys.append(f"pmid:{a.pmid}")
    if a.doi:
        keys.append(f"doi:{a.doi.lower()}")
    if a.title:
        keys.append(f"title:{_title_key(a.title)}|{a.year}")
    return keys


def deduplicate(articles: list[Article]) -> list[Article]:
    """Rule E — a record is a duplicate if it shares PMID, DOI, or normalized
    title+year with one already kept."""
    seen: set[str] = set()
    unique: list[Article] = []
    for a in articles:
        keys = _dedup_keys(a)
        if any(k in seen for k in keys):
            continue
        seen.update(keys)
        unique.append(a)
    return unique


def validate_batch(
    articles: list[Article], now: date, window_years: int = 5
) -> list[tuple[Article, ValidationResult]]:
    """Dedup, then validate each surviving record."""
    return [
        (a, validate(a, now=now, window_years=window_years))
        for a in deduplicate(articles)
    ]
