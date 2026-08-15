"""RED-first tests for the deterministic grounding verifier.

This module is the feature's hallucination control. `summarizer.py` *asks* the
model not to invent; this *checks*. No LLM and no network are involved, so
every rule here is exactly reproducible.

The chain under test is:  abstract  ⊇  quoted spans  ⊇  every number shown.
"""
import pytest

from app.protocols.grounding import (
    normalize,
    number_set,
    verify_record,
)
from app.protocols.models import NOT_REPORTED

ABSTRACT = (
    "Background: Insertional Achilles tendinopathy is common in runners. "
    "Methods: Forty-two participants were randomised to an eccentric loading "
    "programme performing three sets of 15 repetitions twice daily. "
    "The intervention was delivered over 12 weeks with weekly supervision. "
    "Results: VISA-A scores improved by 18 points in the eccentric group "
    "compared with the control group (p=0.03)."
)


# ----------------------------------------------------------------- helpers


def record(**kwargs) -> dict:
    base = {
        "name": "Eccentric loading",
        # The model must quote every sentence it draws a number from — the
        # dose sentence AND the results sentence. That is the contract the
        # verifier enforces, not an incidental detail of this fixture.
        "evidence_spans": [
            "performing three sets of 15 repetitions twice daily",
            "delivered over 12 weeks with weekly supervision",
            "VISA-A scores improved by 18 points in the eccentric group",
        ],
        "dosage": "3 sets of 15 repetitions, twice daily",
        "duration": "12 weeks",
        "reported_effect": "VISA-A improved by 18 points",
        "population": "Runners with insertional Achilles tendinopathy",
    }
    base.update(kwargs)
    return base


# ------------------------------------------------------------ normalization


def test_normalize_collapses_case_punctuation_and_whitespace():
    assert normalize("Three  SETS, of 15 (reps)!") == normalize("three sets of 15 reps")


def test_number_set_expands_number_words():
    assert {"3", "15"} <= number_set("three sets of 15 repetitions")


def test_number_set_normalizes_thousands_and_decimals():
    assert number_set("1,200 participants over 2.50 years") == {"1200", "2.5"}


def test_number_set_reads_twice_and_once_as_numbers():
    assert {"2"} <= number_set("twice daily")
    assert {"1"} <= number_set("once weekly")


# ------------------------------------------------------------ span checking


def test_record_survives_when_every_span_is_quoted_from_the_abstract():
    verified = verify_record(record(), ABSTRACT)
    assert verified is not None
    assert verified.dropped_fields == []
    assert verified.dosage == "3 sets of 15 repetitions, twice daily"


def test_record_is_rejected_when_a_span_is_not_in_the_abstract():
    bad = record(evidence_spans=["participants performed daily aquatic therapy"])
    assert verify_record(bad, ABSTRACT) is None


def test_record_is_rejected_when_it_quotes_nothing():
    assert verify_record(record(evidence_spans=[]), ABSTRACT) is None


def test_span_matching_tolerates_reformatted_whitespace_and_case():
    ok = record(evidence_spans=["Three   Sets  of  15   Repetitions"])
    assert verify_record(ok, ABSTRACT) is not None


# --------------------------------------------------------- number grounding


def test_invented_dosage_number_is_blanked_not_shown():
    bad = record(dosage="4 sets of 20 repetitions")
    verified = verify_record(bad, ABSTRACT)
    assert verified is not None, "an unsupported dosage must not reject the study"
    assert verified.dosage == NOT_REPORTED
    assert "dosage" in verified.dropped_fields


def test_invented_duration_is_blanked_independently_of_dosage():
    bad = record(duration="24 weeks")
    verified = verify_record(bad, ABSTRACT)
    assert verified.duration == NOT_REPORTED
    assert verified.dosage != NOT_REPORTED
    assert verified.dropped_fields == ["duration"]


def test_invented_effect_size_is_blanked():
    bad = record(reported_effect="VISA-A improved by 31 points")
    verified = verify_record(bad, ABSTRACT)
    assert verified.reported_effect == NOT_REPORTED


def test_number_present_in_abstract_but_absent_from_the_quoted_spans_is_blanked():
    """The chain is abstract > spans > numbers. A number that exists somewhere
    in the abstract but not in the sentences the model actually quoted is not
    evidence for this claim."""
    bad = record(dosage="42 repetitions")  # 42 is the sample size, not a dose
    verified = verify_record(bad, ABSTRACT)
    assert verified.dosage == NOT_REPORTED


def test_effect_claim_needs_its_own_sentence_quoted():
    """'18 points' is in the abstract, but a record that only quotes the dose
    sentences has not shown its working for the result."""
    dose_spans_only = record(
        evidence_spans=["performing three sets of 15 repetitions twice daily"],
        duration=NOT_REPORTED,
    )
    verified = verify_record(dose_spans_only, ABSTRACT)
    assert verified.reported_effect == NOT_REPORTED
    assert verified.dropped_fields == ["reported_effect"]
    assert verified.dosage == "3 sets of 15 repetitions, twice daily"


def test_number_free_text_needs_no_numeric_support():
    ok = record(dosage="progressive loading to tolerance")
    verified = verify_record(ok, ABSTRACT)
    assert verified.dosage == "progressive loading to tolerance"


def test_already_not_reported_fields_are_left_alone_and_not_flagged():
    ok = record(duration=NOT_REPORTED)
    verified = verify_record(ok, ABSTRACT)
    assert verified.duration == NOT_REPORTED
    assert verified.dropped_fields == []


def test_pmid_is_attached_from_the_caller_never_from_the_model():
    verified = verify_record(record(pmid="99999999"), ABSTRACT, pmid="12345678")
    assert verified.pmid == "12345678"


def test_record_without_a_name_is_rejected():
    assert verify_record(record(name="  "), ABSTRACT) is None


@pytest.mark.parametrize("blank", ["", "   ", None])
def test_empty_abstract_rejects_everything(blank):
    assert verify_record(record(), blank) is None
