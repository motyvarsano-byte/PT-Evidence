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
    """An illustration for a treatment method.

    Two kinds, always disclosed via `is_academic`/`source_name` — never
    silently mixed:
    - `is_academic=True` — a figure from a PMC Open Access article, shown
      with its published caption verbatim.
    - `is_academic=False` — a non-clinical illustration (currently
      Wikimedia Commons), shown only when no PMC figure exists for the
      method, and always labelled with where it came from.

    `source_id` is a stable identifier scoped to `source_name` (a PMCID for
    PMC, a Commons file title for Wikimedia) — used to build the source link
    and to stop the same illustration appearing under two methods.
    """

    source_id: str
    image_url: str
    caption: str
    article_url: str
    license: str | None = None
    from_result_set: bool = False
    has_steps: bool = False
    score: int = 0
    is_academic: bool = True
    source_name: str = "PMC"


@dataclass
class TreatmentMethod:
    """One clustered treatment method and the studies that report it."""

    name: str
    records: list[InterventionRecord] = field(default_factory=list)
    figure: Figure | None = None
