"""Tests for PMC figure selection.

The failure this module exists to prevent: showing a forest plot, a CONSORT
diagram or an MRI slice under a heading that says "step-by-step". A figure
that is merely *from the right paper* is not automatically an illustration of
the treatment, so caption content — not provenance alone — decides.

Selection logic is pure; the network layer is exercised separately with a
fake session.
"""
from app.protocols.figures import (
    IMAGE_BASE,
    clean_caption,
    has_step_markers,
    score_item,
    select_figure,
    topic_terms,
)


def item(caption, pmcid="1", pmid="", img="/imgs/512/1/1/fig1.png", title=""):
    return {
        "pmcid": pmcid,
        "pmid": pmid,
        "imgLarge": img,
        "title": title,
        "image": {"caption": caption},
    }


EXERCISE_CAP = (
    "Eccentric exercise as performed in the current study. Step 1: Perform "
    "heel raise with unaffected leg; step 2: Transfer weight to affected leg."
)
PLAIN_EXERCISE_CAP = "Patient performing the bridging exercise in the training protocol."
FOREST_CAP = "Forest plot of pain outcomes at 12 weeks (random-effects model)."


# ------------------------------------------------------------------ caption


def test_search_highlight_tags_are_stripped_but_the_words_are_untouched():
    assert clean_caption("<b>Eccentric</b> exercise, step 1: heel raise") == (
        "Eccentric exercise, step 1: heel raise"
    )


def test_caption_whitespace_is_collapsed_without_rewording():
    assert clean_caption("Step 1:\n  Perform   heel raise") == "Step 1: Perform heel raise"


def test_missing_caption_is_empty_not_none():
    assert clean_caption(None) == ""


# ------------------------------------------------------------- step markers


def test_numbered_steps_are_detected():
    assert has_step_markers("Step 1: heel raise; step 2: lower slowly")


def test_lettered_panels_are_detected():
    assert has_step_markers("Exercise positions (A) supine, (B) side-lying")


def test_a_plain_caption_has_no_steps():
    assert not has_step_markers("Patient performing a bridging exercise")


# -------------------------------------------------------------------- gates


def test_results_artefacts_are_vetoed_outright():
    for caption in [
        FOREST_CAP,
        "CONSORT flow diagram of participant recruitment.",
        "PRISMA flow chart of study selection.",
        "Kaplan-Meier survival curve for time to return to sport.",
        "Sagittal MRI showing the Achilles tendon.",
        "Risk of bias summary across included trials.",
    ]:
        assert score_item(item(caption)) is None, caption


def test_a_results_figure_that_never_says_forest_plot_is_still_vetoed():
    """Caught in the browser on a live run: this exact caption was shown as
    an illustration of eccentric loading. A figure that reports statistics
    is a results figure whatever it calls itself."""
    caption = (
        "Standardised mean differences for outcomes of pain & function "
        "following intervention with exercise modalities. EE = eccentric "
        "exercise; SWT = shock wave therapy."
    )
    terms = topic_terms(["eccentric loading"])
    assert score_item(item(caption), required_terms=terms) is None


def test_other_statistical_captions_are_vetoed_too():
    for caption in [
        "Pooled effect size for pain at 12 weeks in the exercise group.",
        "Odds ratio for return to sport after eccentric training.",
        "Correlation between training volume and VISA-A exercise scores.",
    ]:
        assert score_item(item(caption)) is None, caption


def test_an_outcomes_summary_bar_chart_is_vetoed():
    """Live finding: a PMC figure captioned "Summary of incontinence
    outcomes for different combinations of physical therapy... black and
    grey [bars for] statistically significant / non-significant measures"
    was selected as a pelvic-floor-muscle-training illustration — it is a
    results bar chart, not a treatment photograph, and named no term
    already on the veto list."""
    caption = (
        "Summary of incontinence outcomes for different combinations of "
        "physical therapy. Total number of positive and statistically "
        "significant measures of incontinence (black) and non-significant "
        "measures of incontinence (grey) for different combinations."
    )
    assert score_item(item(caption)) is None


def test_a_veto_beats_everything_including_being_the_cited_study():
    assert score_item(item(FOREST_CAP, pmid="55"), result_pmids={"55"}) is None


def test_a_caption_with_no_treatment_vocabulary_is_not_shown():
    assert score_item(item("Study site location and enrolment timeline.")) is None


def test_exercise_vocabulary_alone_qualifies():
    assert score_item(item(PLAIN_EXERCISE_CAP)) is not None


# ------------------------------------------------- must be about THIS method


def test_generic_words_never_become_match_terms():
    """'therapy' or 'programme' would match almost any figure, so they carry
    no evidence that the picture is about this treatment."""
    assert topic_terms(["exercise therapy programme"]) == set()
    assert topic_terms(["extracorporeal shockwave therapy"]) == {
        "extracorporeal", "shockwave",
    }


def test_the_pathology_alone_does_not_qualify_a_figure():
    """Regression: a bridging-exercise photograph from a genuine Achilles
    paper appeared under "Education / advice" because the caption's article
    mentioned Achilles. Right body part, wrong treatment."""
    terms = topic_terms(["patient education and advice"])
    achilles_figure = item(
        "Offset bridging exercise", title="Exercise for Achilles tendinopathy"
    )
    assert score_item(achilles_figure, required_terms=terms) is None


def test_a_figure_of_a_different_treatment_is_rejected():
    """Regression from the live run: searching "corticosteroid injection
    achilles tendinopathy" returned a bridging-exercise photograph, and the
    panel showed it under the injection heading."""
    terms = topic_terms(["corticosteroid injection"])
    assert score_item(item("Offset bridging exercise"), required_terms=terms) is None


def test_a_figure_that_names_the_treatment_passes():
    terms = topic_terms(["corticosteroid injection"])
    caption = "Ultrasound-guided corticosteroid injection technique, step 1."
    assert score_item(item(caption), required_terms=terms) is not None


def test_the_article_title_can_supply_the_match():
    terms = topic_terms(["extracorporeal shockwave therapy"])
    figure = item(
        "Devices investigated in the present study. (A) Working principle.",
        title="Comparison of extracorporeal shock wave devices",
    )
    assert score_item(figure, required_terms=terms) is not None


def test_a_method_with_no_specific_wording_gets_no_figure_at_all():
    """The "protocol not specified" bucket cannot verify relevance, so it
    must show no picture rather than a decorative one."""
    from app.protocols.figures import OpenIFigureSource

    class ExplodingSession:
        def get(self, url, timeout=None):
            raise AssertionError("must not reach the network")

    source = OpenIFigureSource(session=ExplodingSession(), min_interval=0)
    assert source.find_figure("achilles", "Exercise therapy (protocol not specified)",
                              source_names=["exercise therapy"]) is None


def test_the_same_figure_is_not_offered_twice_in_one_panel():
    assert select_figure([item(PLAIN_EXERCISE_CAP, "7")], set(), exclude_ids={"7"}) is None


def test_an_item_without_an_image_url_is_unusable():
    assert score_item(item(EXERCISE_CAP, img="")) is None


# ------------------------------------------------------------------ ranking


def test_step_by_step_captions_outrank_plain_exercise_captions():
    assert score_item(item(EXERCISE_CAP)) > score_item(item(PLAIN_EXERCISE_CAP))


def test_a_figure_from_a_study_in_the_results_outranks_an_outside_one():
    inside = score_item(item(PLAIN_EXERCISE_CAP, pmid="55"), result_pmids={"55"})
    outside = score_item(item(PLAIN_EXERCISE_CAP, pmid="99"), result_pmids={"55"})
    assert inside > outside


# ---------------------------------------------------------------- selection


def test_select_returns_the_best_qualifying_figure():
    figure = select_figure(
        [item(FOREST_CAP, "1"), item(PLAIN_EXERCISE_CAP, "2"), item(EXERCISE_CAP, "3")],
        result_pmids=set(),
    )
    assert figure.source_id == "3"
    assert figure.has_steps is True
    assert figure.image_url.startswith(IMAGE_BASE)
    assert figure.article_url.endswith("PMC3")
    assert figure.is_academic is True
    assert figure.source_name == "PMC"


def test_a_service_failure_is_raised_not_reported_as_no_figure():
    """The caller caches "nothing qualified" for a month, so the two
    outcomes must be distinguishable."""
    import pytest

    from app.protocols.figures import FigureLookupError, OpenIFigureSource

    class DeadSession:
        def get(self, url, timeout=None):
            raise OSError("connection reset")

    source = OpenIFigureSource(session=DeadSession(), min_interval=0, max_retries=0)
    with pytest.raises(FigureLookupError):
        source.find_figure("achilles tendinopathy", "eccentric loading")


def test_select_returns_nothing_rather_than_a_bad_figure():
    assert select_figure([item(FOREST_CAP, "1")], result_pmids=set()) is None
    assert select_figure([], result_pmids=set()) is None


def test_the_caption_shown_is_the_source_caption_verbatim():
    figure = select_figure([item("<b>Bridging</b> exercise protocol.", "7")], set())
    assert figure.caption == "Bridging exercise protocol."


def test_from_result_set_is_marked_so_the_ui_can_say_so():
    inside = select_figure([item(PLAIN_EXERCISE_CAP, "2", pmid="55")], {"55"})
    outside = select_figure([item(PLAIN_EXERCISE_CAP, "2", pmid="99")], {"55"})
    assert inside.from_result_set is True
    assert outside.from_result_set is False


def test_license_is_only_set_when_actually_verified():
    plain = select_figure([item(PLAIN_EXERCISE_CAP, "2")], set())
    assert plain.license is None

    licensed = select_figure(
        [item(PLAIN_EXERCISE_CAP, "2")], set(), license_for=lambda pmcid: "CC BY 4.0"
    )
    assert licensed.license == "CC BY 4.0"

    undeclared = select_figure(
        [item(PLAIN_EXERCISE_CAP, "2")], set(), license_for=lambda pmcid: "none"
    )
    assert undeclared.license is None


def test_an_open_license_breaks_a_tie_towards_the_reusable_figure():
    figure = select_figure(
        [item(PLAIN_EXERCISE_CAP, "unlicensed"), item(PLAIN_EXERCISE_CAP, "licensed")],
        set(),
        license_for=lambda pmcid: "CC BY 4.0" if pmcid == "licensed" else "none",
    )
    assert figure.source_id == "licensed"


# ------------------------------------------------------- CompositeFigureSource


def test_composite_prefers_the_primary_source():
    from app.protocols.figures import CompositeFigureSource
    from app.protocols.models import Figure

    primary_figure = Figure(source_id="p1", image_url="u", caption="c", article_url="a")

    class Primary:
        def find_figure(self, *a, **kw):
            return primary_figure

    class Fallback:
        def find_figure(self, *a, **kw):
            raise AssertionError("must not be called when the primary succeeds")

    source = CompositeFigureSource(Primary(), Fallback())
    assert source.find_figure("x", "y") is primary_figure


def test_composite_falls_back_when_the_primary_finds_nothing():
    from app.protocols.figures import CompositeFigureSource
    from app.protocols.models import Figure

    fallback_figure = Figure(source_id="w1", image_url="u", caption="c", article_url="a",
                             is_academic=False, source_name="Wikimedia Commons")

    class Primary:
        def find_figure(self, *a, **kw):
            return None

    class Fallback:
        def find_figure(self, *a, **kw):
            return fallback_figure

    source = CompositeFigureSource(Primary(), Fallback())
    result = source.find_figure("x", "y")
    assert result is fallback_figure
    assert result.is_academic is False


def test_composite_falls_back_when_the_primary_raises():
    from app.protocols.figures import CompositeFigureSource, FigureLookupError
    from app.protocols.models import Figure

    fallback_figure = Figure(source_id="w1", image_url="u", caption="c", article_url="a")

    class Primary:
        def find_figure(self, *a, **kw):
            raise FigureLookupError("PMC unavailable")

    class Fallback:
        def find_figure(self, *a, **kw):
            return fallback_figure

    source = CompositeFigureSource(Primary(), Fallback())
    assert source.find_figure("x", "y") is fallback_figure


def test_composite_with_no_fallback_behaves_like_the_primary_alone():
    from app.protocols.figures import CompositeFigureSource

    class Primary:
        def find_figure(self, *a, **kw):
            return None

    source = CompositeFigureSource(Primary(), fallback=None)
    assert source.find_figure("x", "y") is None


def test_composite_raises_when_primary_fails_and_there_is_no_fallback():
    import pytest

    from app.protocols.figures import CompositeFigureSource, FigureLookupError

    class Primary:
        def find_figure(self, *a, **kw):
            raise FigureLookupError("PMC unavailable")

    source = CompositeFigureSource(Primary(), fallback=None)
    with pytest.raises(FigureLookupError):
        source.find_figure("x", "y")


def test_composite_caches_nothing_as_found_only_when_every_tried_source_answered():
    """Regression risk: if the primary fails and the fallback merely finds
    nothing, that must NOT be reported as a clean 'no figure exists' — the
    caller would cache that for a month, hiding a PMC figure that a retry
    might have found."""
    import pytest

    from app.protocols.figures import CompositeFigureSource, FigureLookupError

    class FailingPrimary:
        def find_figure(self, *a, **kw):
            raise FigureLookupError("PMC unavailable")

    class EmptyFallback:
        def find_figure(self, *a, **kw):
            return None

    source = CompositeFigureSource(FailingPrimary(), EmptyFallback())
    with pytest.raises(FigureLookupError):
        source.find_figure("x", "y")


def test_composite_raises_when_both_sources_fail():
    import pytest

    from app.protocols.figures import CompositeFigureSource, FigureLookupError

    class FailingPrimary:
        def find_figure(self, *a, **kw):
            raise FigureLookupError("PMC unavailable")

    class FailingFallback:
        def find_figure(self, *a, **kw):
            raise FigureLookupError("Wikimedia unavailable")

    source = CompositeFigureSource(FailingPrimary(), FailingFallback())
    with pytest.raises(FigureLookupError):
        source.find_figure("x", "y")


def test_composite_forwards_all_arguments_to_both_sources():
    from app.protocols.figures import CompositeFigureSource

    calls = []

    class Primary:
        def find_figure(self, pathology, intervention, result_pmids=None,
                        source_names=None, exclude_ids=None):
            calls.append(("primary", pathology, intervention, result_pmids,
                         source_names, exclude_ids))
            return None

    class Fallback:
        def find_figure(self, pathology, intervention, result_pmids=None,
                        source_names=None, exclude_ids=None):
            calls.append(("fallback", pathology, intervention, result_pmids,
                         source_names, exclude_ids))
            return None

    source = CompositeFigureSource(Primary(), Fallback())
    source.find_figure("achilles", "eccentric loading", {"1"}, ["eccentric exercise"], {"used"})

    assert calls == [
        ("primary", "achilles", "eccentric loading", {"1"}, ["eccentric exercise"], {"used"}),
        ("fallback", "achilles", "eccentric loading", {"1"}, ["eccentric exercise"], {"used"}),
    ]
