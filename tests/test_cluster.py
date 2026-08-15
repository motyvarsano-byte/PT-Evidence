"""Tests for intervention-name clustering.

Clustering only ever groups rows for display; it never merges the rows
themselves, so a wrong merge is a presentation error rather than an evidence
error. The rules are still worth pinning down: over-merging would imply two
studies agree when they do not.
"""
from app.protocols.cluster import GENERIC_EXERCISE, canonical_name, cluster_records
from app.protocols.models import InterventionRecord


def rec(name, pmid="1"):
    return InterventionRecord(pmid=pmid, name=name, evidence_spans=["x"])


# ------------------------------------------------------------- canonical map


def test_curated_synonyms_collapse_to_one_clinical_label():
    assert canonical_name("eccentric exercise") == canonical_name("Eccentric loading programme")
    assert canonical_name("PFMT") == canonical_name("pelvic floor muscle training")
    assert canonical_name("ESWT") == canonical_name("extracorporeal shockwave therapy")
    assert canonical_name("Kegel exercises") == canonical_name("pelvic floor muscle training")


def test_canonical_label_is_a_readable_clinical_name():
    assert canonical_name("PFMT") == "Pelvic floor muscle training"
    assert canonical_name("eccentric exercise") == "Eccentric loading"


def test_distinct_interventions_are_not_collapsed():
    assert canonical_name("manual therapy") != canonical_name("eccentric loading")
    assert canonical_name("aerobic exercise") != canonical_name("aquatic exercise")
    assert canonical_name("dry needling") != canonical_name("acupuncture")


def test_unmapped_names_keep_their_own_wording_tidied():
    assert canonical_name("  scapular   retraction DRILLS ") == "Scapular retraction drills"


# ---------------------------------------------------------------- clustering


def test_records_sharing_a_canonical_name_form_one_method():
    methods = cluster_records([
        rec("eccentric exercise", "1"),
        rec("Eccentric loading programme", "2"),
        rec("manual therapy", "3"),
    ])
    by_name = {m.name: m for m in methods}
    assert set(by_name) == {"Eccentric loading", "Manual therapy"}
    assert len(by_name["Eccentric loading"].records) == 2


def test_near_identical_unmapped_names_merge_by_token_similarity():
    methods = cluster_records([
        rec("wrist proprioception drills", "1"),
        rec("proprioception drills for the wrist", "2"),
    ])
    assert len(methods) == 1
    assert len(methods[0].records) == 2


def test_similar_looking_but_different_interventions_stay_apart():
    methods = cluster_records([
        rec("aerobic exercise", "1"),
        rec("aquatic exercise", "2"),
    ])
    assert len(methods) == 2


def test_methods_are_ordered_by_how_many_studies_support_them():
    methods = cluster_records([
        rec("manual therapy", "1"),
        rec("eccentric exercise", "2"),
        rec("eccentric loading", "3"),
        rec("eccentric training", "4"),
    ])
    assert methods[0].name == "Eccentric loading"
    assert len(methods[0].records) == 3


def test_the_same_study_is_never_counted_twice_in_one_method():
    methods = cluster_records([
        rec("eccentric exercise", "1"),
        rec("eccentric loading", "1"),
    ])
    assert len(methods) == 1
    assert len(methods[0].records) == 1


def test_empty_input_yields_no_methods():
    assert cluster_records([]) == []


# --------------------------------------------------------- generic bucket


def test_unspecified_exercise_wording_collapses_into_one_honest_bucket():
    """Regression: a live Achilles panel produced 'Exercise programme',
    'Exercise therapy' and 'Daily physiotherapy' as three separate
    single-study headings that implied three distinct treatments."""
    methods = cluster_records([
        rec("exercise therapy", "1"),
        rec("exercise programme", "2"),
        rec("daily physiotherapy", "3"),
    ])
    assert len(methods) == 1
    assert methods[0].name == GENERIC_EXERCISE
    assert len(methods[0].records) == 3


def test_a_named_technique_never_falls_into_the_generic_bucket():
    for name in ["eccentric exercise", "aquatic exercise therapy",
                 "pelvic floor muscle training", "isometric exercise programme"]:
        assert canonical_name(name) != GENERIC_EXERCISE, name
