"""RED-first tests for the grounded AI summarizer (PRD §3.4).

Hard rules under test:
- No abstract -> no summarization attempt (never invent from a title).
- No API client -> explicit "no_api_key" status, evidence still displayable.
- LLM failure -> "error" status, never a fabricated summary.
- Summaries are cached; changing the source abstract invalidates the cache.
- The LLM never controls source identifiers (schema has no citation fields;
  extra keys are stripped).

A fake Gemini client is used because real calls require a paid API key —
the live path is exercised manually once a key is configured.
"""
import json

import pytest

from app.evidence.models import Article
from app.store import Store
from app.summarizer import SUMMARY_FIELDS, Summarizer, summary_cache_key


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
        if self.outer.fail_first:
            self.outer.fail_first -= 1
            raise self.outer.transient_exc
        if self.outer.exc is not None:
            raise self.outer.exc
        return self.outer.response


class FakeGemini:
    """Mimics the google.genai.Client surface the summarizer calls:
    client.models.generate_content(...) -> response.text / response.candidates.
    """

    def __init__(self, payload=None, exc=None, finish_reason="STOP",
                 fail_first=0, transient_exc=None):
        self.calls = []
        self.exc = exc
        # `fail_first` transient failures, then the normal response — models
        # the real "503 high demand" spikes the Gemini endpoint returns.
        self.fail_first = fail_first
        self.transient_exc = transient_exc or _ServerError(503, "UNAVAILABLE. high demand")
        self.response = _Response(payload or {}, finish_reason=finish_reason)
        self.models = _Models(self)


class _ServerError(Exception):
    """Shaped like google.genai.errors.APIError: carries a `code`."""

    def __init__(self, code, message):
        super().__init__(f"{code} {message}")
        self.code = code


def _payload(**overrides):
    payload = {field: f"Value for {field}" for field in SUMMARY_FIELDS}
    payload.update(overrides)
    return payload


def _article(pmid="1", abstract="A real abstract with findings.", **kw):
    defaults = dict(
        pmid=pmid,
        title="Study title",
        abstract=abstract,
        journal="J",
        year=2026,
        publication_types=["Randomized Controlled Trial"],
    )
    defaults.update(kw)
    return Article(**defaults)


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()


def test_no_abstract_returns_no_abstract_status_without_calling_llm(store):
    client = FakeGemini(_payload())
    s = Summarizer(store, client=client)
    result = s.summarize(_article(abstract=""), "Randomized Controlled Trial")
    assert result["status"] == "no_abstract"
    assert client.calls == []


def test_no_client_returns_no_api_key_status(store):
    s = Summarizer(store, client=None)
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "no_api_key"


def test_successful_summary_returns_all_fields(store):
    client = FakeGemini(_payload())
    s = Summarizer(store, client=client)
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "ok"
    for field in SUMMARY_FIELDS:
        assert result["summary"][field] == f"Value for {field}"


def test_summary_is_cached_second_call_skips_llm(store):
    client = FakeGemini(_payload())
    s = Summarizer(store, client=client)
    first = s.summarize(_article(), "Randomized Controlled Trial")
    second = s.summarize(_article(), "Randomized Controlled Trial")
    assert len(client.calls) == 1
    assert second["status"] == "ok"
    assert second["summary"] == first["summary"]


def test_changed_abstract_invalidates_cache(store):
    client = FakeGemini(_payload())
    s = Summarizer(store, client=client)
    s.summarize(_article(abstract="Version one."), "Randomized Controlled Trial")
    s.summarize(_article(abstract="Version two, corrected."),
                "Randomized Controlled Trial")
    assert len(client.calls) == 2


def test_cache_key_depends_on_abstract_model_and_prompt_version():
    a1 = _article(abstract="one")
    a2 = _article(abstract="two")
    assert summary_cache_key(a1, model="m") != summary_cache_key(a2, model="m")
    assert summary_cache_key(a1, model="m") != summary_cache_key(a1, model="other")


def test_llm_exception_returns_error_status_not_a_summary(store):
    client = FakeGemini(exc=RuntimeError("api down"))
    s = Summarizer(store, client=client)
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "error"
    assert "summary" not in result


def test_non_stop_finish_reason_returns_error_not_partial_content(store):
    client = FakeGemini(_payload(), finish_reason="SAFETY")
    s = Summarizer(store, client=client)
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "error"


def test_extra_llm_keys_are_stripped_llm_never_controls_source_fields(store):
    payload = _payload(pmid="99999", url="https://evil.example.com", doi="10.1/fake")
    client = FakeGemini(payload)
    s = Summarizer(store, client=client)
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "ok"
    assert "pmid" not in result["summary"]
    assert "url" not in result["summary"]
    assert "doi" not in result["summary"]


def test_malformed_llm_output_returns_error(store):
    client = FakeGemini()
    client.response.text = "not json at all"
    s = Summarizer(store, client=client)
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "error"


def test_grounding_prompt_contains_only_source_material(store):
    client = FakeGemini(_payload())
    s = Summarizer(store, client=client)
    article = _article(abstract="UNIQUE-ABSTRACT-TOKEN")
    s.summarize(article, "Randomized Controlled Trial")
    (call,) = client.calls
    user_text = json.dumps(call["contents"])
    assert "UNIQUE-ABSTRACT-TOKEN" in user_text
    # No tools (search/browsing/function-calling) are ever attached.
    assert "tools" not in call
    # Structured output is enforced via a JSON schema, not free text.
    assert call["config"].response_mime_type == "application/json"
    assert call["config"].response_schema["required"] == SUMMARY_FIELDS


def test_model_thinking_is_disabled_so_the_budget_funds_the_answer(store):
    """Thinking tokens are billed against max_output_tokens on a thinking model.

    With thinking left on, a long abstract burned ~3.9k of the 4k budget on
    reasoning and the JSON answer was cut off mid-string (finish MAX_TOKENS),
    which the finish-reason gate correctly reported as "error" — i.e. no
    summary at all for exactly the longest, most informative studies.
    Grounded field extraction at temperature 0 does not need reasoning tokens.
    """
    client = FakeGemini(_payload())
    s = Summarizer(store, client=client)
    s.summarize(_article(), "Randomized Controlled Trial")
    (call,) = client.calls
    thinking = call["config"].thinking_config
    assert thinking is not None, "thinking must be explicitly configured, not left to the model default"
    assert thinking.thinking_budget == 0


def test_transient_provider_error_is_retried_and_then_succeeds(store):
    """Gemini returns 503 "high demand" sporadically; a single-user app that
    gives up on the first one shows "summary unavailable" for a study that is
    perfectly summarizable a second later."""
    client = FakeGemini(_payload(), fail_first=2)
    s = Summarizer(store, client=client, retry_delays=(0, 0))
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "ok"
    assert len(client.calls) == 3


def test_retries_are_bounded_and_still_fail_safe(store):
    client = FakeGemini(_payload(), fail_first=99)
    s = Summarizer(store, client=client, retry_delays=(0, 0))
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "error"
    assert "summary" not in result
    assert len(client.calls) == 3


def test_permanent_error_is_not_retried(store):
    """A 404 (unknown model) will never succeed on retry — retrying it just
    makes every article detail view hang for the retry backoff."""
    client = FakeGemini(_payload(), fail_first=99,
                        transient_exc=_ServerError(404, "NOT_FOUND"))
    s = Summarizer(store, client=client, retry_delays=(0, 0))
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "error"
    assert len(client.calls) == 1


def test_a_400_that_survives_dropping_the_thinking_config_is_permanent(store):
    """The thinking-config fallback gets exactly one shot; a 400 that persists
    without it is a genuinely bad request and must stop there."""
    client = FakeGemini(_payload(), fail_first=99,
                        transient_exc=_ServerError(400, "INVALID_ARGUMENT"))
    s = Summarizer(store, client=client, retry_delays=(0, 0))
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "error"
    assert len(client.calls) == 2
    assert client.calls[0]["config"].thinking_config is not None
    assert client.calls[1]["config"].thinking_config is None


def test_quota_exhaustion_is_reported_distinctly_not_as_a_generic_failure(store):
    """A 429 means "come back shortly", not "this study cannot be summarized" —
    the free Gemini tier caps requests per minute, so the UI must be able to
    say something the user can act on."""
    client = FakeGemini(_payload(), fail_first=99,
                        transient_exc=_ServerError(429, "RESOURCE_EXHAUSTED"))
    s = Summarizer(store, client=client, retry_delays=(0, 0))
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "rate_limited"
    assert "summary" not in result


def test_model_that_rejects_a_thinking_budget_still_gets_a_summary(store):
    """Not every Gemini model accepts thinking_budget=0 — the lite tier rejects
    it with 400 INVALID_ARGUMENT. That must degrade to the model's own default
    rather than making every summary permanently unavailable."""
    class _PickyModels(_Models):
        def generate_content(self, **kwargs):
            self.outer.calls.append(kwargs)
            if kwargs["config"].thinking_config is not None:
                raise _ServerError(400, "INVALID_ARGUMENT")
            return self.outer.response

    client = FakeGemini(_payload())
    client.models = _PickyModels(client)
    s = Summarizer(store, client=client, retry_delays=(0, 0))
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "ok"
    assert client.calls[-1]["config"].thinking_config is None
    # The rejection is remembered, so the next article does not pay for it.
    s.summarize(_article(pmid="2"), "Randomized Controlled Trial")
    assert client.calls[-1]["config"].thinking_config is None
    assert len(client.calls) == 3


def test_truncated_output_is_retried_too(store):
    """MAX_TOKENS is not an exception — it comes back as a normal response with
    a non-STOP finish reason, so the retry loop must cover it as well."""
    client = FakeGemini(_payload(), finish_reason="MAX_TOKENS")
    s = Summarizer(store, client=client, retry_delays=(0, 0))
    result = s.summarize(_article(), "Randomized Controlled Trial")
    assert result["status"] == "error"
    assert len(client.calls) == 3
