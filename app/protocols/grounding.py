"""Deterministic grounding verification — no LLM, no network.

The summarizer instructs the model not to invent. This module checks. Every
value the treatment panel displays must survive the chain:

    abstract  ⊇  the spans the model quoted  ⊇  every number in the claim

A model that cannot quote the abstract does not get to make a claim about it
(the record is rejected outright), and a number that does not appear in the
quoted text is blanked to the PRD's "Not reported…" string rather than shown.

The remaining, deliberately accepted limitation: a number can be quoted from
the right sentence and still be given the wrong role (a sample size presented
as a repetition count). Requiring the number to appear in the *quoted span*
rather than anywhere in the abstract narrows that window substantially, but
it does not close it — which is why every row also links to its source.
"""
from __future__ import annotations

import re

from .models import NOT_REPORTED, InterventionRecord

# Fields carrying a clinical claim, in the order failures are reported.
VERIFIED_FIELDS = ("dosage", "duration", "reported_effect", "population")

_NUMBER_RE = re.compile(r"\d[\d,]*(?:\.\d+)?")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

# Number words a clinical abstract realistically uses for a dose. Kept small
# and literal: guessing wider risks inventing support for a fabricated number.
_WORD_NUMBERS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90, "hundred": 100,
    # Frequency words that stand in for a count in a dose.
    "once": 1, "twice": 2, "thrice": 3, "single": 1, "daily": 1,
}


def normalize(text: str | None) -> str:
    """Casefold and reduce to alphanumeric tokens separated by single spaces.

    Applied identically to both sides of every comparison, so a span that
    differs from the abstract only in case, punctuation or line wrapping
    still matches."""
    if not text:
        return ""
    return _NON_ALNUM_RE.sub(" ", str(text).casefold()).strip()


def _canonical_number(raw: str) -> str:
    """'1,200' -> '1200', '2.50' -> '2.5', '12' -> '12'."""
    value = raw.replace(",", "")
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    return value or "0"


def number_set(text: str | None) -> set[str]:
    """Every quantity `text` asserts, as canonical strings.

    Digits and number-words both count, so "three sets of 15" in the source
    supports "3 sets of 15" in the extraction — a legitimate reformatting is
    not punished, while a number with no basis in the source has nowhere to
    match."""
    if not text:
        return set()
    numbers = {_canonical_number(raw) for raw in _NUMBER_RE.findall(str(text))}
    numbers.update(
        str(_WORD_NUMBERS[token])
        for token in normalize(text).split()
        if token in _WORD_NUMBERS
    )
    return numbers


def spans_are_quoted(spans: list[str], abstract: str) -> bool:
    """True when every span is genuinely a passage of the abstract."""
    haystack = normalize(abstract)
    if not haystack:
        return False
    for span in spans:
        needle = normalize(span)
        if not needle or needle not in haystack:
            return False
    return True


def verify_record(
    data: dict, abstract: str | None, pmid: str = ""
) -> InterventionRecord | None:
    """Return a verified record, or None when the extraction cannot be trusted.

    `pmid` comes from the caller's validated Article — never from the model,
    which is why any pmid key inside `data` is ignored outright.
    """
    if not (abstract or "").strip():
        return None

    name = str(data.get("name") or "").strip()
    if not name:
        return None

    spans = [str(s).strip() for s in (data.get("evidence_spans") or []) if str(s).strip()]
    if not spans or not spans_are_quoted(spans, abstract):
        return None

    supported = set()
    for span in spans:
        supported |= number_set(span)

    values: dict[str, str] = {}
    dropped: list[str] = []
    for field in VERIFIED_FIELDS:
        value = str(data.get(field) or "").strip()
        if not value or value == NOT_REPORTED:
            values[field] = NOT_REPORTED
            continue
        if not number_set(value) <= supported:
            values[field] = NOT_REPORTED
            dropped.append(field)
            continue
        values[field] = value

    return InterventionRecord(
        pmid=pmid,
        name=name,
        evidence_spans=spans,
        dropped_fields=dropped,
        **values,
    )
