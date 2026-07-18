"""Data model for a validated evidence record.

Kept deliberately small: this is the retrieval + validation spike, so the
model only carries what those two steps need. Source identifiers and the
source URL are produced programmatically here (never by an LLM), per the PRD.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Article:
    pmid: str
    title: str
    abstract: str = ""
    journal: str = ""
    journal_iso: str = ""
    year: int | None = None
    # Best-available full publication date (ISO yyyy-mm-dd); missing month/day
    # default to 01. Used for feed recency windows, never for validation.
    pub_date: str = ""
    publication_types: list[str] = field(default_factory=list)
    doi: str | None = None
    authors: list[str] = field(default_factory=list)
    mesh_terms: list[str] = field(default_factory=list)
    # RefType values from CommentsCorrectionsList (e.g. "RetractionIn"),
    # used by the validator to enforce Rule F (retractions/corrections).
    correction_reftypes: list[str] = field(default_factory=list)
    source: str = "PubMed"

    @property
    def url(self) -> str:
        return f"https://pubmed.ncbi.nlm.nih.gov/{self.pmid}/"
