"""Tests for the per-study treatment extractor.

The extractor's contract, in order of importance:
- The model sees exactly ONE abstract per call. It can therefore not
  attribute one study's protocol to another.
- Whatever the model returns passes the deterministic grounding verifier
  before it leaves this module. A hallucinated dose never reaches the store,
  let alone the UI.
- Identifiers come from the validated Article, never from the model.
- Failure degrades to "no treatment rows", never to a fabricated row and
  never to an exception.

A fake Gemini client is used, as in test_summarizer.py.
"""
import json

import pytest

from app.evidence.models import Article
from app.protocols.extractor import (
    ProtocolExtractor,
    protocol_cache_key,
)
from app.protocols.models import NOT_REPORTED
from app.store import Store

ABSTRACT = (
    "Methods: Sixty adults with knee osteoarthritis were randomised to a "
    "supervised resistance training programme of 3 sets of 12 repetitions, "
    "three times per week for 8 weeks, or to usual care. "
    "Results: The training group improved WOMAC function by 9 points."
)

GOOD_PAYLOAD = {
    "is_treatment_study": True,
    "interventions": [
        {
            "name": "resistance training",
            "evidence_spans": [
                "a supervised resistance training programme of 3 sets of 12 repetitions",
                "three times per week for 8 weeks",
            ],
            "dosage": "3 sets of 12 repetitions, three times per week",
            "duration": "8 weeks",
            "reported_effect": NOT_REPORTED,
            "population": "Adults with knee osteoarthritis",
        }
    ],
}


class _Candidate:
    def __init__(self, finish_reason):
        self.finish_reason = finish_reason


class _Response:
    def __init__(self, payload, finish_reason="STOP"):
        self.text = json.dumps(payload)
        self.candidates = [_Candidate(finish_reason)]


class _Models:
    def __init__(self, outer):
        self.outer = outer

    def generate_content(self, **kwargs):
        self.outer.calls.append(kwargs)
        if self.outer.exc is not None:
            raise self.outer.exc
        return _Response(self.outer.payload)


class FakeClient:
    def __init__(self, payload=None, exc=None):
        self.payload = payload if payload is not None else GOOD_PAYLOAD
        self.exc = exc
        self.calls = []
        self.models = _Models(self)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.db")


def article(pmid="111", abstract=ABSTRACT):
    return Article(
        pmid=pmid,
        title="Resistance training for knee osteoarthritis",
        abstract=abstract,
        journal="J Physiother",
        year=2025,
        publication_types=["Randomized Controlled Trial"],
    )


def extractor(store, client=None, **kw):
    return ProtocolExtractor(store, client=client, retry_delays=(), **kw)


# ------------------------------------------------------------------- happy


def test_extracts_a_grounded_treatment_row(store):
    result = extractor(store, FakeClient()).extract(article(), "Randomized Controlled Trial")
    assert result["status"] == "ok"
    (row,) = result["records"]
    assert row.name == "resistance training"
    assert row.dosage == "3 sets of 12 repetitions, three times per week"
    assert row.duration == "8 weeks"
    assert row.dropped_fields == []


def test_pmid_comes_from_the_article_not_the_model(store):
    payload = json.loads(json.dumps(GOOD_PAYLOAD))
    payload["interventions"][0]["pmid"] = "666"
    result = extractor(store, FakeClient(payload)).extract(article("111"), "RCT")
    assert result["records"][0].pmid == "111"


def test_the_model_receives_only_this_studys_abstract(store):
    client = FakeClient()
    extractor(store, client).extract(article(), "RCT")
    sent = json.dumps(client.calls[0]["contents"])
    assert ABSTRACT[:60] in sent
    assert "usual care" in sent
    # No tool/browsing capability is ever configured.
    assert "tools" not in client.calls[0]


# ------------------------------------------------------- grounding enforced


def test_a_hallucinated_dose_is_stripped_before_it_leaves_the_extractor(store):
    payload = json.loads(json.dumps(GOOD_PAYLOAD))
    payload["interventions"][0]["dosage"] = "5 sets of 30 repetitions"
    result = extractor(store, FakeClient(payload)).extract(article(), "RCT")
    row = result["records"][0]
    assert row.dosage == NOT_REPORTED
    assert row.dropped_fields == ["dosage"]


def test_an_intervention_that_does_not_quote_the_abstract_is_dropped_entirely(store):
    payload = json.loads(json.dumps(GOOD_PAYLOAD))
    payload["interventions"][0]["evidence_spans"] = ["participants received acupuncture"]
    result = extractor(store, FakeClient(payload)).extract(article(), "RCT")
    assert result["records"] == []
    assert result["status"] == "ok"


def test_a_non_treatment_study_yields_no_rows(store):
    result = extractor(
        store, FakeClient({"is_treatment_study": False, "interventions": []})
    ).extract(article(), "Cohort Study")
    assert result["records"] == []


# ------------------------------------------------------------------ failure


def test_no_abstract_means_no_extraction_attempt(store):
    client = FakeClient()
    result = extractor(store, client).extract(article(abstract="   "), "RCT")
    assert result["status"] == "no_abstract"
    assert result["records"] == []
    assert client.calls == []


def test_missing_client_reports_no_api_key_without_raising(store):
    result = extractor(store, None).extract(article(), "RCT")
    assert result["status"] == "no_api_key"
    assert result["records"] == []


def test_permanent_llm_failure_degrades_to_error_not_an_exception(store):
    result = extractor(store, FakeClient(exc=ValueError("boom"))).extract(article(), "RCT")
    assert result["status"] == "error"
    assert result["records"] == []


def test_rate_limiting_is_reported_distinctly(store):
    exc = RuntimeError("429 RESOURCE_EXHAUSTED")
    result = extractor(store, FakeClient(exc=exc)).extract(article(), "RCT")
    assert result["status"] == "rate_limited"


# ------------------------------------------------------------- concurrency


def test_a_model_that_rejects_thinking_budget_is_handled_once_and_retried(store):
    """The lite model answers 400 INVALID_ARGUMENT for thinking_budget. That
    is recoverable: drop the setting and try again."""
    class Rejecting(FakeClient):
        def __init__(self):
            super().__init__()
            self.rejected = 0

    client = Rejecting()
    original = client.models.generate_content

    def generate(**kwargs):
        config = kwargs["config"]
        if getattr(config, "thinking_config", None) is not None:
            client.rejected += 1
            raise RuntimeError("400 INVALID_ARGUMENT")
        return original(**kwargs)

    client.models.generate_content = generate
    result = extractor(store, client).extract(article(), "RCT")

    assert client.rejected == 1
    assert result["status"] == "ok"
    assert len(result["records"]) == 1


def test_parallel_workers_all_recover_from_the_thinking_budget_rejection(store):
    """Regression: the retry read the shared flag AFTER the call, so when
    several studies were extracted at once the first worker flipped it and
    every other worker concluded it had never sent the setting — turning a
    recoverable rejection into a permanent error for those studies."""
    import threading
    from concurrent.futures import ThreadPoolExecutor

    workers = 4
    client = FakeClient()
    original = client.models.generate_content
    # Hold every worker at its FIRST call until all of them have arrived, so
    # the race is guaranteed rather than left to thread scheduling — without
    # this the first worker finishes its whole recovery before the second
    # even starts, and the bug stays invisible.
    barrier = threading.Barrier(workers)
    first_call_done = threading.Event()

    def generate(**kwargs):
        if not first_call_done.is_set():
            barrier.wait(timeout=5)
        if getattr(kwargs["config"], "thinking_config", None) is not None:
            raise RuntimeError("400 INVALID_ARGUMENT")
        first_call_done.set()
        return original(**kwargs)

    client.models.generate_content = generate
    ex = extractor(store, client)
    articles = [article(str(i)) for i in range(workers)]

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(lambda a: ex.extract(a, "RCT"), articles))

    assert [r["status"] for r in results] == ["ok"] * workers
    assert all(len(r["records"]) == 1 for r in results)


# ------------------------------------------------------------------- cache


def test_results_are_cached_per_study(store):
    client = FakeClient()
    ex = extractor(store, client)
    ex.extract(article(), "RCT")
    ex.extract(article(), "RCT")
    assert len(client.calls) == 1


def test_changing_the_abstract_invalidates_the_cache(store):
    a, b = article(), article(abstract=ABSTRACT + " Extra reported detail.")
    assert protocol_cache_key(a, model="m") != protocol_cache_key(b, model="m")


def test_cached_rows_come_back_as_records_not_raw_dicts(store):
    client = FakeClient()
    ex = extractor(store, client)
    ex.extract(article(), "RCT")
    again = ex.extract(article(), "RCT")
    assert again["records"][0].duration == "8 weeks"
