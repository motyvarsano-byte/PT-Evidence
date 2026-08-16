"""Tests for the Wikimedia Commons fallback illustration source.

Used only when PMC has nothing (§9 of the design doc: roughly 1 in 5
methods gets a PMC figure at all). Every figure this module returns has
`is_academic=False` — the point of this module is that the app can now show
*something*, never that it can pretend a stock photo is a study figure.

The gates exist because raw Commons search is dangerous for this domain:
measured live, a plain search for "eccentric loading" returns an engineering
paper on helical springs before anything about exercise, and results include
un-displayable files (PDF scans, .webm video clips) alongside real photos.
"""
import urllib.parse

import pytest

from app.protocols.wikimedia import (
    WikimediaFigureSource,
    WikimediaLookupError,
    _clean_title,
    _is_image_file,
    score_item,
    select_figure,
)


def page(title, url="https://example.org/thumb.png", license="CC BY-SA 4.0"):
    return {"title": title, "url": url, "license": license}


# ------------------------------------------------------------------ title


def test_file_prefix_and_extension_are_stripped_for_display():
    assert _clean_title("File:Dry Needling on forearm 2.jpg") == "Dry Needling on forearm 2"


def test_title_without_a_file_prefix_is_left_alone():
    assert _clean_title("Eccentric Exercise.png") == "Eccentric Exercise"


# -------------------------------------------------------------------- gates


def test_non_image_files_are_rejected():
    assert not _is_image_file("File:Some Study.pdf")
    assert not _is_image_file("File:Kegel Demonstration.webm")
    assert _is_image_file("File:Eccentric Exercise.png")
    assert _is_image_file("File:Diagram.svg")


def test_an_engineering_result_is_rejected_by_the_domain_veto():
    """Live finding: a plain search for 'eccentric loading' returns a paper
    on helical spring deformation before anything about exercise."""
    p = page("File:A study of the deformation of helical springs under "
             "eccentric loading.png")
    assert score_item(p, required_terms={"eccentric", "loading"}) is None


def test_a_clinically_relevant_title_is_accepted():
    p = page("File:Eccentric Exercise.png")
    assert score_item(p, required_terms={"eccentric"}) is not None


def test_a_title_with_no_matching_treatment_word_is_rejected():
    p = page("File:Sunset over the harbour.jpg")
    assert score_item(p, required_terms={"eccentric", "loading"}) is None


def test_a_file_without_a_declared_license_is_rejected():
    p = page("File:Dry Needling on forearm.jpg", license=None)
    assert score_item(p, required_terms={"needling"}) is None


def test_a_file_without_a_usable_url_is_rejected():
    p = page("File:Dry Needling on forearm.jpg", url="")
    assert score_item(p, required_terms={"needling"}) is None


def test_cardiac_shockwave_therapy_is_vetoed_for_a_musculoskeletal_query():
    """Live finding: 'shockwave therapy' is used in both cardiology (for
    ischaemia) and orthopedics (ESWT for tendinopathy). A search for the PT
    method returned 'Intracorporeal Cardiac Shockwave Therapy.jpg' as its
    ONLY passing candidate — not because it ranked highest, but because the
    genuinely relevant hit ('ESWT for lateral epicondylitis.jpg') uses the
    abbreviation and never matched the literal word 'shockwave' at all, so
    nothing else survived the gate to outrank the wrong organ."""
    p = page("File:Intracorporeal Cardiac Shockwave Therapy.jpg")
    assert score_item(p, required_terms={"shockwave", "shock", "wave"}) is None


def test_only_one_matching_term_out_of_several_required_still_qualifies():
    """ANY match, not ALL — 'Kinesio Taping.jpg' should qualify on 'taping'
    alone even though it doesn't say 'kinesio' the way the study did... the
    other way round too: a file needs only one of the treatment's words."""
    p = page("File:Taping technique for shoulder.jpg")
    assert score_item(p, required_terms={"kinesio", "taping"}) is not None


# ---------------------------------------------------------------- selection


def test_select_prefers_the_figure_with_more_matching_terms():
    weak = page("File:Loading protocol diagram.png")
    strong = page("File:Eccentric Loading Exercise.png")
    figure = select_figure([weak, strong], required_terms={"eccentric", "loading"})
    assert "Eccentric Loading" in figure.caption


def test_select_returns_none_when_nothing_qualifies():
    assert select_figure([page("File:Random unrelated topic.jpg")],
                         required_terms={"eccentric"}) is None
    assert select_figure([], required_terms={"eccentric"}) is None


def test_selected_figure_is_marked_non_academic_and_labelled():
    figure = select_figure([page("File:Eccentric Exercise.png")],
                           required_terms={"eccentric"})
    assert figure.is_academic is False
    assert figure.source_name == "Wikimedia Commons"
    assert figure.from_result_set is False


def test_the_caption_is_the_cleaned_filename_never_edited_content():
    figure = select_figure([page("File:Dry Needling on forearm 2.jpg")],
                           required_terms={"needling"})
    assert figure.caption == "Dry Needling on forearm 2"


def test_the_article_url_points_at_the_commons_file_page():
    figure = select_figure([page("File:Eccentric Exercise.png")],
                           required_terms={"eccentric"})
    assert figure.article_url == (
        "https://commons.wikimedia.org/wiki/File:Eccentric_Exercise.png"
    )


def test_license_is_whatever_commons_declared_verbatim():
    figure = select_figure([page("File:Eccentric Exercise.png", license="Public domain")],
                           required_terms={"eccentric"})
    assert figure.license == "Public domain"


def test_excluded_ids_are_skipped_for_cross_method_dedup():
    p = page("File:Eccentric Exercise.png")
    assert select_figure([p], required_terms={"eccentric"},
                         exclude_ids={"File:Eccentric Exercise.png"}) is None


# --------------------------------------------------------------- the source


class FakeSession:
    def __init__(self, pages=None, exc=None):
        self.pages = pages or []
        self.exc = exc
        self.calls = 0

    def get(self, url, timeout=None):
        self.calls += 1
        if self.exc:
            raise self.exc
        return FakeResponse(self.pages)


class FakeResponse:
    def __init__(self, pages):
        self.pages = pages

    def raise_for_status(self):
        pass

    def json(self):
        return {
            "query": {
                "pages": {
                    str(i): {
                        "title": p["title"],
                        "imageinfo": [{
                            "thumburl": p.get("url", ""),
                            "extmetadata": {
                                "LicenseShortName": {"value": p.get("license")},
                            },
                        }],
                    }
                    for i, p in enumerate(self.pages)
                }
            }
        }


def source(pages=None, exc=None, **kw):
    return WikimediaFigureSource(session=FakeSession(pages, exc), min_interval=0, **kw)


def test_the_default_session_sends_a_descriptive_user_agent():
    """Root cause of a live failure (2026-08-16): Wikimedia's API returns
    403 Forbidden for requests with no User-Agent header — confirmed by
    reproducing the exact request with and without one. Wikimedia's policy
    requires a descriptive UA identifying the application and a contact,
    the same courtesy `PubMedClient` already extends to NCBI."""
    src = WikimediaFigureSource()
    ua = src.session.headers.get("User-Agent", "")
    assert "pt-evidence" in ua.casefold()
    assert "@" in ua  # a contact address, per Wikimedia's UA policy


def test_a_caller_supplied_session_is_never_have_its_headers_overridden():
    """A caller providing their own session (e.g. the test fakes above, or
    a future shared session) is trusted to have already configured it."""
    fake = FakeSession()
    WikimediaFigureSource(session=fake)
    assert not hasattr(fake, "headers") or "User-Agent" not in getattr(fake, "headers", {})


def test_find_figure_returns_the_best_result(monkeypatch):
    src = source(pages=[{"title": "File:Eccentric Exercise.png", "license": "CC0",
                         "url": "https://upload.wikimedia.org/thumb.png"}])
    figure = src.find_figure("achilles tendinopathy", "eccentric loading")
    assert figure is not None
    assert figure.is_academic is False


def test_find_figure_returns_none_when_nothing_qualifies():
    src = source(pages=[{"title": "File:Unrelated.jpg", "license": "CC0",
                         "url": "https://upload.wikimedia.org/thumb.jpg"}])
    assert src.find_figure("achilles tendinopathy", "eccentric loading") is None


def test_find_figure_raises_on_a_network_failure():
    src = source(exc=OSError("connection reset"), max_retries=0)
    with pytest.raises(WikimediaLookupError):
        src.find_figure("achilles tendinopathy", "eccentric loading")


def test_find_figure_with_no_specific_wording_returns_none_without_a_network_call():
    """Same rule as the PMC source: the 'protocol not specified' bucket has
    no vocabulary strong enough to verify relevance, so no picture is even
    searched for."""
    class ExplodingSession:
        def get(self, url, timeout=None):
            raise AssertionError("must not reach the network")

    src = WikimediaFigureSource(session=ExplodingSession(), min_interval=0)
    result = src.find_figure(
        "achilles", "Exercise therapy (protocol not specified)",
        source_names=["exercise therapy"],
    )
    assert result is None


def test_the_query_uses_the_treatments_own_wording_not_the_pathology():
    """Live finding: Commons search is AND-only. Combining the treatment
    name with the pathology (as the PMC source does) collapsed 10/10 test
    treatments to zero results; searching on the treatment alone found
    something for 9/10."""
    captured = {}

    class RecordingSession(FakeSession):
        def get(self, url, timeout=None):
            captured["url"] = url
            return super().get(url, timeout)

    src = WikimediaFigureSource(
        session=RecordingSession([{"title": "File:Eccentric Exercise.png", "license": "CC0"}]),
        min_interval=0,
    )
    src.find_figure("achilles tendinopathy", "eccentric loading",
                    source_names=["eccentric exercise"])
    assert "achilles" not in captured["url"].casefold()
    assert "eccentric" in captured["url"].casefold()


def test_a_declined_license_field_produces_no_figure_not_a_crash():
    src = source(pages=[{"title": "File:Eccentric Exercise.png", "license": None}])
    assert src.find_figure("x", "eccentric loading") is None


def test_book_scans_are_vetoed_regardless_of_vocabulary_match():
    """Live finding: an Internet-Archive book-scan upload used 'eccentric'
    to mean an odd person, not a training method, and slipped past the
    vocabulary gate because the word matched. '(IA ' marks the whole
    category of scanned-document uploads, and none of them are clinical
    photographs regardless of which words are in the caption."""
    p = page(
        "File:Opie Read in the Ozarks, including many of the rich, rare, "
        "quaint, eccentric, ignorant and superstitious sayings (IA "
        "opiereadinozarks00read).jpg"
    )
    assert score_item(p, required_terms={"eccentric"}) is None


def test_excessively_long_titles_are_rejected_as_bibliographic_scans():
    """Live finding: the SAME book was also uploaded by a different bot
    under a numeric Flickr/BHL-style identifier with no '(IA ' marker —
    'Opie Read in the Ozarks, including many of the rich, rare, quaint,
    eccentric, ignorant and superstitious sayings of the natives of
    Missouri and Arkansaw (1905) (14766353081).jpg', 177 characters — so a
    single filename-pattern veto cannot be chased indefinitely. Measured
    against real Commons results: legitimate modern clinical photo/diagram
    titles top out around 93 characters ('Exercise-induced cardiac growth -
    Cardiac remodeling from Aerobic and Resistance exercise.png'); antique
    book-title dumps run far longer. A generous length cap catches the
    whole category without needing to know every bot's naming convention."""
    p = page(
        "File:Opie Read in the Ozarks, including many of the rich, rare, "
        "quaint, eccentric, ignorant and superstitious sayings of the "
        "natives of Missouri and Arkansaw (1905) (14766353081).jpg"
    )
    assert score_item(p, required_terms={"eccentric"}) is None


def test_a_realistically_long_but_legitimate_title_still_passes():
    """The cap must not be so tight it rejects real, slightly verbose
    photo titles — this one (93 characters) was a genuine Commons hit."""
    p = page(
        "File:Exercise-induced cardiac growth - Cardiac remodeling from "
        "Aerobic and Resistance exercise.png"
    )
    assert score_item(p, required_terms={"exercise"}) is not None


# --------------------------------------------------- multi-candidate query


class SequenceSession:
    """Returns a different canned page-list per call, keyed by which query
    string the URL contains — lets a test assert exactly which candidate
    queries were tried and in what order."""

    def __init__(self, by_query: dict):
        self.by_query = by_query
        self.queries_seen = []

    def get(self, url, timeout=None):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["gsrsearch"][0]
        self.queries_seen.append(query)
        return FakeResponse(self.by_query.get(query, []))


def test_shorter_candidate_phrasings_are_tried_before_longer_ones():
    """Live finding: a verbose extracted phrase like 'eccentric
    rehabilitation protocol' (one study's exact wording) rarely matches a
    Commons file title, while a short common phrase like 'eccentric
    exercise' often does. Shorter candidates go first."""
    session = SequenceSession({
        "eccentric training": [],
        "eccentric exercises": [],
        "Eccentric loading": [
            {"title": "File:Eccentric Loading Exercise.png", "license": "CC0",
             "url": "https://upload.wikimedia.org/thumb.png"},
        ],
    })
    src = WikimediaFigureSource(session=session, min_interval=0)
    figure = src.find_figure(
        "achilles tendinopathy", "Eccentric loading",
        source_names=["eccentric training", "eccentric exercises"],
    )
    assert figure is not None
    assert "Eccentric Loading Exercise" in figure.caption
    assert session.queries_seen == ["eccentric training", "eccentric exercises",
                                    "Eccentric loading"]


def test_the_search_stops_at_the_first_candidate_that_finds_something():
    session = SequenceSession({
        "eccentric exercise": [
            {"title": "File:Eccentric Exercise.png", "license": "CC0",
             "url": "https://upload.wikimedia.org/thumb.png"},
        ],
        "Eccentric loading": [
            {"title": "File:Also Eccentric Exercise.png", "license": "CC0",
             "url": "https://upload.wikimedia.org/other.png"},
        ],
    })
    src = WikimediaFigureSource(session=session, min_interval=0)
    src.find_figure("x", "Eccentric loading", source_names=["eccentric exercise"])
    assert session.queries_seen == ["eccentric exercise"], (
        "must not search a second candidate once the first one succeeds"
    )


def test_duplicate_candidate_phrasings_are_only_searched_once():
    session = SequenceSession({"eccentric exercise": []})
    src = WikimediaFigureSource(session=session, min_interval=0)
    src.find_figure("x", "eccentric exercise", source_names=["eccentric exercise",
                                                              "Eccentric Exercise"])
    assert len(session.queries_seen) == 1


def test_the_number_of_candidates_tried_is_bounded():
    session = SequenceSession({})
    src = WikimediaFigureSource(session=session, min_interval=0)
    src.find_figure(
        "x", "a", source_names=["one two", "three four five", "six seven eight nine",
                                "ten eleven twelve thirteen fourteen",
                                "fifteen sixteen seventeen eighteen nineteen twenty"],
    )
    assert len(session.queries_seen) <= 3
