"""RED-first tests for the hard-gate validation rules (PRD §3.3).

The validator is the core of the spike: a record may be displayed only if it
passes every gate. Tests use real Article objects (no mocks) and also run the
whole real fixture through the batch pipeline.
"""
from datetime import date
from pathlib import Path

import pytest

from app.evidence.models import Article
from app.evidence.parser import parse_efetch_xml
from app.evidence.validator import deduplicate, validate, validate_batch

NOW = date(2026, 7, 18)
FIXTURE = Path(__file__).parent / "fixtures" / "efetch_sample.xml"


def make_article(**overrides) -> Article:
    base = dict(
        pmid="10000001",
        title="Exercise therapy for knee osteoarthritis: a systematic review",
        abstract="Some abstract text.",
        journal="Journal of Physiotherapy",
        year=2025,
        publication_types=["Journal Article", "Systematic Review"],
        doi="10.1000/example",
        source="PubMed",
    )
    base.update(overrides)
    return Article(**base)


# --- Rule A: approved source ------------------------------------------------

def test_approved_pubmed_source_passes():
    result = validate(make_article(), now=NOW)
    assert result.eligible is True
    assert result.reasons == []


def test_non_approved_source_is_rejected():
    result = validate(make_article(source="Semantic Scholar"), now=NOW)
    assert result.eligible is False
    assert "REJECT_SOURCE" in result.reasons


# --- Rule B: provenance -----------------------------------------------------

def test_missing_title_fails_provenance():
    result = validate(make_article(title=""), now=NOW)
    assert result.eligible is False
    assert "REJECT_PROVENANCE" in result.reasons


def test_missing_year_fails_provenance():
    result = validate(make_article(year=None), now=NOW)
    assert result.eligible is False
    assert "REJECT_PROVENANCE" in result.reasons


def test_missing_pmid_fails_provenance():
    result = validate(make_article(pmid=""), now=NOW)
    assert result.eligible is False
    assert "REJECT_PROVENANCE" in result.reasons


# --- Rule D: excluded content ----------------------------------------------

def test_editorial_is_excluded():
    result = validate(make_article(publication_types=["Editorial"]), now=NOW)
    assert result.eligible is False
    assert "REJECT_EXCLUDED_TYPE" in result.reasons


def test_letter_is_excluded():
    result = validate(make_article(publication_types=["Letter"]), now=NOW)
    assert result.eligible is False
    assert "REJECT_EXCLUDED_TYPE" in result.reasons


def test_empty_publication_types_fails_conservatively():
    result = validate(make_article(publication_types=[]), now=NOW)
    assert result.eligible is False
    assert "REJECT_UNKNOWN_TYPE" in result.reasons
    assert result.evidence_class == "Unknown"


# --- Rule F: retractions ----------------------------------------------------

def test_retraction_by_publication_type_is_rejected():
    result = validate(
        make_article(publication_types=["Journal Article", "Retracted Publication"]),
        now=NOW,
    )
    assert result.eligible is False
    assert "REJECT_RETRACTED" in result.reasons


def test_retraction_by_correction_reftype_is_rejected():
    result = validate(
        make_article(
            publication_types=["Journal Article", "Randomized Controlled Trial"],
            correction_reftypes=["RetractionIn"],
        ),
        now=NOW,
    )
    assert result.eligible is False
    assert "REJECT_RETRACTED" in result.reasons


# --- Five-year rolling window ----------------------------------------------

def test_out_of_window_is_rejected():
    result = validate(make_article(year=2019), now=NOW)
    assert result.eligible is False
    assert "REJECT_OUT_OF_WINDOW" in result.reasons


def test_boundary_year_is_included():
    # now=2026, window=5 -> cutoff year 2021 inclusive
    result = validate(make_article(year=2021), now=NOW, window_years=5)
    assert result.eligible is True


# --- Rule G: evidence classification ---------------------------------------

def test_classifies_systematic_review():
    result = validate(make_article(publication_types=["Systematic Review"]), now=NOW)
    assert result.evidence_class == "Systematic Review / Meta-analysis"


def test_classifies_rct():
    result = validate(
        make_article(publication_types=["Randomized Controlled Trial"]), now=NOW
    )
    assert result.evidence_class == "Randomized Controlled Trial"


def test_classifies_bare_journal_article_as_other_study_and_keeps_it():
    result = validate(make_article(publication_types=["Journal Article"]), now=NOW)
    assert result.evidence_class == "Other Study"
    assert result.eligible is True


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


def test_all_violations_are_collected():
    result = validate(
        make_article(year=2010, publication_types=["Editorial"], source="Blog"),
        now=NOW,
    )
    assert set(result.reasons) >= {
        "REJECT_SOURCE",
        "REJECT_EXCLUDED_TYPE",
        "REJECT_OUT_OF_WINDOW",
    }


# --- Rule E: deduplication --------------------------------------------------

def test_dedup_by_pmid():
    a = make_article(pmid="111")
    b = make_article(pmid="111", title="different title but same pmid")
    assert len(deduplicate([a, b])) == 1


def test_dedup_by_doi_when_pmid_absent():
    a = make_article(pmid="", doi="10.1/x")
    b = make_article(pmid="", doi="10.1/x")
    assert len(deduplicate([a, b])) == 1


def test_dedup_by_normalized_title_and_year():
    a = make_article(pmid="1", doi=None, title="Frozen Shoulder Exercise Therapy", year=2024)
    b = make_article(pmid="2", doi=None, title="frozen  shoulder   exercise therapy.", year=2024)
    assert len(deduplicate([a, b])) == 1


def test_dedup_keeps_distinct_records():
    a = make_article(pmid="1")
    b = make_article(pmid="2", title="A totally different study", doi="10.2/y")
    assert len(deduplicate([a, b])) == 2


# --- Integration over the real captured fixture ----------------------------

def test_full_pipeline_over_fixture_admits_only_sr_and_rct():
    articles = parse_efetch_xml(FIXTURE.read_bytes())
    results = validate_batch(articles, now=NOW)
    eligible = {a.pmid for a, r in results if r.eligible}
    assert eligible == {"42445160", "42275424"}

    reasons = {a.pmid: r.reasons for a, r in results}
    assert "REJECT_EXCLUDED_TYPE" in reasons["42430686"]  # editorial
    assert "REJECT_RETRACTED" in reasons["41656643"]      # retracted
    assert "REJECT_EXCLUDED_TYPE" in reasons["42454459"]  # letter
