"""RED-first tests for clinical relevance scoring (PRD §1.3/§3.1/§2.3).

Scoring is a pure, deterministic function over metadata a record already
carries (title/abstract/MeSH) -- it only orders already-eligible records,
never decides eligibility.
"""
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
