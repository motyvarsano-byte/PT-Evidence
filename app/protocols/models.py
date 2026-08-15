"""Data model for the treatment-methods panel.

Every field that can carry a clinical claim is produced by the extractor and
then re-checked by `grounding`; nothing reaches the UI without passing that
check. Identifiers and URLs are built programmatically from the validated
Article record — never by the LLM — exactly as the PRD requires for summaries.
"""
from __future__ import annotations

from dataclasses import dataclass, field

# The PRD's mandated phrasing for information the source does not contain.
# Reused verbatim so the panel speaks the same language as the summaries.
NOT_REPORTED = "Not reported in available source information."


@dataclass
class InterventionRecord:
    """One treatment as reported by ONE study."""

    pmid: str
    name: str
    evidence_spans: list[str] = field(default_factory=list)
    dosage: str = NOT_REPORTED
    duration: str = NOT_REPORTED
    reported_effect: str = NOT_REPORTED
    population: str = NOT_REPORTED
    # Fields the grounding verifier blanked, so the behaviour is auditable
    # rather than silent.
    dropped_fields: list[str] = field(default_factory=list)


@dataclass
class Figure:
    """A figure from a PMC article, shown with its caption verbatim."""

    pmcid: str
    image_url: str
    caption: str
    article_url: str
    license: str | None = None
    from_result_set: bool = False
    has_steps: bool = False
    score: int = 0


@dataclass
class TreatmentMethod:
    """One clustered treatment method and the studies that report it."""

    name: str
    records: list[InterventionRecord] = field(default_factory=list)
    figure: Figure | None = None
