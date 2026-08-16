"""Tests for the treatment-methods panel: orchestration and the API surface.

What matters here is that the panel never overstates what the evidence says:
one row per study, identifiers from the validated record, an explicit status
when the panel is empty, and a picture failure that cannot take the evidence
down with it.
"""
import pytest
from fastapi.testclient import TestClient

from app.evidence.models import Article
from app.main import create_app
from app.protocols.models import NOT_REPORTED, Figure, InterventionRecord
from app.protocols.service import (
    build_panel,
    figure_cache_key,
    figure_for_method,
    select_studies,
)
from app.store import Store
from app.summarizer import Summarizer

from tests.test_api import FakePubMed


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "protocol.db")
    yield s
    s.close()


def article(pmid, types=("Randomized Controlled Trial",), abstract="An abstract.", year=2025):
    return Article(
        pmid=pmid,
        title=f"Study {pmid}",
        abstract=abstract,
        journal="Test Journal",
        year=year,
        pub_date=f"{year}-06-01",
        publication_types=list(types),
    )


class FakeExtractor:
    """Returns pre-verified records; grounding itself is covered elsewhere."""

    def __init__(self, by_pmid=None, status="ok"):
        self.by_pmid = by_pmid or {}
        self.status = status
        self.seen = []

    def extract(self, art, evidence_class):
        self.seen.append(art.pmid)
        return {"status": self.status, "records": self.by_pmid.get(art.pmid, [])}


class FakeFigures:
    def __init__(self, figure=None, boom=False):
        self.figure = figure
        self.boom = boom
        self.calls = []

    def find_figure(self, pathology, intervention, result_pmids=None,
                    source_names=None, exclude_ids=None):
        self.calls.append((pathology, intervention, tuple(source_names or ())))
        if self.boom:
            raise RuntimeError("Open-i unavailable")
        if self.figure and self.figure.source_id in (exclude_ids or set()):
            return None
        return self.figure


def rec(pmid, name="eccentric exercise", **kw):
    base = dict(
        pmid=pmid, name=name, evidence_spans=["quoted"],
        dosage="3 sets of 15", duration="12 weeks",
        reported_effect=NOT_REPORTED, population=NOT_REPORTED,
    )
    base.update(kw)
    return InterventionRecord(**base)


FIGURE = Figure(
    source_id="4981065",
    image_url="https://openi.nlm.nih.gov/imgs/512/x.png",
    caption="Step 1: heel raise; step 2: lower slowly.",
    article_url="https://www.ncbi.nlm.nih.gov/pmc/articles/PMC4981065",
    license="CC BY 4.0",
    has_steps=True,
)


# ------------------------------------------------------------------ service


def test_studies_reporting_the_same_treatment_form_one_method(store):
    pairs = [(article("1"), "Randomized Controlled Trial"),
             (article("2"), "Systematic Review / Meta-analysis")]
    extractor = FakeExtractor({"1": [rec("1")], "2": [rec("2", "eccentric loading")]})

    panel = build_panel(store, extractor, None, pairs, "achilles tendinopathy")

    assert panel["status"] == "ok"
    (method,) = panel["methods"]
    assert method["name"] == "Eccentric loading"
    assert method["study_count"] == 2
    assert method["evidence_mix"] == {
        "Randomized Controlled Trial": 1, "Systematic Review / Meta-analysis": 1,
    }


def test_every_row_carries_its_own_study_identifier_and_link(store):
    pairs = [(article("1"), "Randomized Controlled Trial")]
    panel = build_panel(store, FakeExtractor({"1": [rec("1")]}), None, pairs, "x")
    (row,) = panel["methods"][0]["rows"]
    assert row["pmid"] == "1"
    assert row["url"] == "https://pubmed.ncbi.nlm.nih.gov/1/"
    assert row["dosage"] == "3 sets of 15"


def test_methods_are_ordered_by_the_strongest_evidence_behind_them(store):
    pairs = [(article("1"), "Randomized Controlled Trial"),
             (article("2"), "Systematic Review / Meta-analysis")]
    extractor = FakeExtractor({"1": [rec("1", "dry needling")],
                               "2": [rec("2", "manual therapy")]})
    panel = build_panel(store, extractor, None, pairs, "x")
    assert [m["name"] for m in panel["methods"]] == ["Manual therapy", "Dry needling"]


def test_rows_within_a_method_lead_with_the_strongest_study(store):
    pairs = [(article("1", year=2025), "Randomized Controlled Trial"),
             (article("2", year=2021), "Systematic Review / Meta-analysis")]
    extractor = FakeExtractor({"1": [rec("1")], "2": [rec("2")]})
    panel = build_panel(store, extractor, None, pairs, "x")
    assert [r["pmid"] for r in panel["methods"][0]["rows"]] == ["2", "1"]


def test_studies_without_an_abstract_are_never_sent_for_extraction(store):
    pairs = [(article("1", abstract="  "), "Randomized Controlled Trial"),
             (article("2"), "Randomized Controlled Trial")]
    extractor = FakeExtractor({"2": [rec("2")]})
    build_panel(store, extractor, None, pairs, "x")
    assert extractor.seen == ["2"]


def test_trials_get_reserved_slots_so_the_panel_is_not_all_reviews():
    """Regression: ranking alone selected ten systematic reviews for
    'achilles tendinopathy', and every dosage came back "not reported"
    because reviews summarise conclusions rather than protocols."""
    reviews = [(article(f"r{i}"), "Systematic Review / Meta-analysis") for i in range(12)]
    trials = [(article(f"t{i}"), "Randomized Controlled Trial") for i in range(6)]

    chosen = select_studies(reviews + trials, limit=10, min_trials=5)

    assert len(chosen) == 10
    assert sum(1 for _, ec in chosen if ec == "Randomized Controlled Trial") == 5


def test_study_selection_keeps_the_pipelines_ranking_order():
    pairs = [(article("a"), "Systematic Review / Meta-analysis"),
             (article("b"), "Randomized Controlled Trial"),
             (article("c"), "Systematic Review / Meta-analysis")]
    assert [a.pmid for a, _ in select_studies(pairs, limit=3, min_trials=1)] == ["a", "b", "c"]


def test_study_selection_does_not_invent_trials_that_are_not_there():
    reviews = [(article(f"r{i}"), "Systematic Review / Meta-analysis") for i in range(3)]
    assert len(select_studies(reviews, limit=10, min_trials=5)) == 3


def test_an_empty_panel_says_why_it_is_empty(store):
    pairs = [(article("1"), "Randomized Controlled Trial")]
    assert build_panel(store, FakeExtractor(status="no_api_key"), None, pairs, "x")[
        "status"] == "no_api_key"
    assert build_panel(store, FakeExtractor(status="rate_limited"), None, pairs, "x")[
        "status"] == "rate_limited"
    assert build_panel(store, FakeExtractor(status="ok"), None, pairs, "x")[
        "status"] == "no_treatments"


# ------------------------------------------------------------------ figures


def test_the_panel_never_waits_for_a_figure(store):
    """Figures are fetched per method on their own request. A measured 79.8s
    Open-i failure must not be able to delay the evidence."""
    pairs = [(article("1"), "Randomized Controlled Trial")]
    figures = FakeFigures(FIGURE)
    panel = build_panel(store, FakeExtractor({"1": [rec("1")]}), figures, pairs, "achilles")

    assert figures.calls == []
    assert panel["figure_methods"] == ["Eccentric loading"]
    assert panel["methods"][0]["figure"] is None


def test_a_figure_is_fetched_and_cached_for_the_pathology_and_method(store):
    pairs = [(article("1"), "Randomized Controlled Trial")]
    figure = figure_for_method(store, FakeExtractor({"1": [rec("1")]}), FakeFigures(FIGURE),
                               pairs, "achilles", "Eccentric loading")

    assert figure["source_id"] == "4981065"
    assert figure["has_steps"] is True
    assert store.get_figure(figure_cache_key("achilles", "Eccentric loading")) is not None


def test_fetching_a_figure_costs_no_further_model_calls(store):
    """The methods are rebuilt from the protocol cache, so the second
    request re-derives them without touching the model."""
    pairs = [(article("1"), "Randomized Controlled Trial")]
    extractor = FakeExtractor({"1": [rec("1")]})
    build_panel(store, extractor, FakeFigures(FIGURE), pairs, "achilles")
    before = list(extractor.seen)
    figure_for_method(store, extractor, FakeFigures(FIGURE), pairs, "achilles",
                      "Eccentric loading")
    assert extractor.seen == before + ["1"], "extraction is cached inside the extractor"


def test_a_cached_absence_of_a_figure_is_not_looked_up_again(store):
    pairs = [(article("1"), "Randomized Controlled Trial")]
    figures = FakeFigures(None)
    extractor = FakeExtractor({"1": [rec("1")]})
    for _ in range(2):
        figure_for_method(store, extractor, figures, pairs, "achilles", "Eccentric loading")
    assert len(figures.calls) == 1


def test_a_failed_lookup_is_not_remembered_as_no_figure_existing(store):
    """Regression: Open-i rate-limits in bursts. Caching an outage as "no
    qualifying figure" would hide a real illustration for a month."""
    pairs = [(article("1"), "Randomized Controlled Trial")]
    extractor = FakeExtractor({"1": [rec("1")]})
    assert figure_for_method(store, extractor, FakeFigures(boom=True), pairs,
                             "achilles", "Eccentric loading") is None
    assert store.get_figure(figure_cache_key("achilles", "Eccentric loading")) is None

    recovered = figure_for_method(store, extractor, FakeFigures(FIGURE), pairs,
                                  "achilles", "Eccentric loading")
    assert recovered["source_id"] == "4981065"


def test_a_non_academic_figure_is_labelled_all_the_way_to_the_json(store):
    """The whole point of the fallback: when it's used, the client must be
    able to tell — the label survives serialization unaltered."""
    illustration = Figure(
        source_id="File:Eccentric Exercise.png",
        image_url="https://upload.wikimedia.org/thumb.png",
        caption="Eccentric Exercise",
        article_url="https://commons.wikimedia.org/wiki/File:Eccentric_Exercise.png",
        license="CC BY-SA 4.0",
        is_academic=False,
        source_name="Wikimedia Commons",
    )
    pairs = [(article("1"), "Randomized Controlled Trial")]
    figure = figure_for_method(store, FakeExtractor({"1": [rec("1")]}),
                               FakeFigures(illustration), pairs, "achilles",
                               "Eccentric loading")

    assert figure["is_academic"] is False
    assert figure["source_name"] == "Wikimedia Commons"
    assert figure["source_id"] == "File:Eccentric Exercise.png"


def test_the_same_figure_is_never_shown_under_two_methods(store):
    """Regression: splitting figures onto their own request gave each lookup
    a fresh, empty "already used" set, so the panel-wide de-duplication
    silently stopped working. Two headings sharing one picture reads as if
    the app picked a stock image."""
    pairs = [(article("1"), "Randomized Controlled Trial"),
             (article("2"), "Randomized Controlled Trial")]
    extractor = FakeExtractor({"1": [rec("1", "eccentric exercise")],
                               "2": [rec("2", "dry needling")]})
    figures = FakeFigures(FIGURE)  # the same figure for whatever is asked

    # Request in the order the client does — the order the panel published.
    panel = build_panel(store, extractor, figures, pairs, "achilles")
    order = panel["figure_methods"]
    assert len(order) == 2

    results = [figure_for_method(store, extractor, figures, pairs, "achilles", name)
               for name in order]

    assert results[0]["source_id"] == "4981065"
    assert results[1] is None, "the second method must not repeat the first's figure"


def test_a_figure_from_a_displayed_study_is_labelled_as_such(store):
    """Regression: the split also dropped the result-set PMIDs, so every
    figure claimed to come from "another PMC article" even when it came
    from a study on screen."""
    pairs = [(article("26893309"), "Randomized Controlled Trial")]
    extractor = FakeExtractor({"26893309": [rec("26893309")]})
    seen = {}

    class RecordingFigures(FakeFigures):
        def find_figure(self, pathology, intervention, result_pmids=None, **kw):
            seen["result_pmids"] = result_pmids
            return self.figure

    figure_for_method(store, extractor, RecordingFigures(FIGURE), pairs,
                      "achilles", "Eccentric loading")
    assert seen["result_pmids"] == {"26893309"}


def test_an_unknown_method_name_yields_no_figure(store):
    pairs = [(article("1"), "Randomized Controlled Trial")]
    assert figure_for_method(store, FakeExtractor({"1": [rec("1")]}), FakeFigures(FIGURE),
                             pairs, "achilles", "Nonexistent method") is None


def test_the_figure_endpoint_survives_an_image_service_outage(store):
    art = article("1")
    pubmed = FakePubMed(pages=[["1"]], articles=[art])
    client = _client(store, FakeExtractor({"1": [rec("1")]}), figures=FakeFigures(boom=True),
                     pubmed=pubmed)
    response = client.get("/api/protocol/figure",
                          params={"q": "achilles", "method": "Eccentric loading"})
    assert response.status_code == 200
    assert response.json() == {"figure": None}


# ---------------------------------------------------------------------- API


def _client(store, extractor=None, figures=None, pubmed=None):
    return TestClient(create_app(
        store=store,
        pubmed=pubmed or FakePubMed(),
        summarizer=Summarizer(store, client=None),
        extractor=extractor,
        figure_source=figures,
    ))


def test_endpoint_returns_the_panel_for_a_pathology(store):
    art = article("1")
    pubmed = FakePubMed(pages=[["1"]], articles=[art])
    client = _client(store, FakeExtractor({"1": [rec("1")]}), pubmed=pubmed)

    body = client.get("/api/protocol", params={"q": "achilles tendinopathy"}).json()

    assert body["status"] == "ok"
    assert body["query"] == "achilles tendinopathy"
    assert body["methods"][0]["name"] == "Eccentric loading"


def test_endpoint_requires_a_query(store):
    assert _client(store, FakeExtractor()).get("/api/protocol", params={"q": "  "}).status_code == 400


def test_endpoint_reports_no_api_key_when_extraction_is_not_configured(store):
    body = _client(store, extractor=None).get("/api/protocol", params={"q": "x"}).json()
    assert body["status"] == "no_api_key"
    assert body["methods"] == []


def test_a_pubmed_outage_is_a_502_with_nothing_substituted(store):
    client = _client(store, FakeExtractor(), pubmed=FakePubMed(fail=True))
    response = client.get("/api/protocol", params={"q": "x"})
    assert response.status_code == 502
    assert "no results substituted" in response.json()["detail"]
