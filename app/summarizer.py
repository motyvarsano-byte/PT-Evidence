"""Grounded AI clinical summaries (PRD §3.4).

Hallucination controls, in order of enforcement strength:
1. The model receives ONLY validated source material (title, abstract,
   structured metadata) — never search results or web content.
2. No tools (search, code execution, function calling) are ever configured
   on the model, so it has no mechanism to retrieve or invent anything
   beyond the text placed in the prompt.
3. Output is locked to a JSON schema via structured outputs, so the response
   always parses and contains exactly the clinical fields we render.
4. Source identifiers (PMID/DOI/URL) are never part of the schema; citations
   are built programmatically from the validated Article record in the UI.
5. Missing information must be reported as "Not reported in available source
   information" rather than inferred.
6. No abstract -> no summary. LLM failure -> the validated record is still
   shown, with the summary marked unavailable.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from .evidence.models import Article
from .store import Store

# The lite tier is the right default for this workload: one grounded
# extraction per opened article, no reasoning required. It also has a far
# more usable free-tier allowance — the full flash model caps the free tier
# at 20 requests *per day*, which a single browsing session exhausts, while
# lite allows 15 per minute. Override with PT_EVIDENCE_MODEL.
DEFAULT_MODEL = os.environ.get("PT_EVIDENCE_MODEL", "gemini-3.5-flash-lite")
PROMPT_VERSION = "2"

# The SDK sets no request timeout of its own; one hung call would hold the
# request (and a worker thread) open indefinitely.
REQUEST_TIMEOUT_MS = 25_000

# The ten clinical sections required by the PRD, plus the short card takeaway.
SUMMARY_FIELDS = [
    "takeaway",
    "clinical_question",
    "study_design",
    "population",
    "intervention",
    "comparator",
    "key_outcomes",
    "main_findings",
    "clinical_takeaways",
    "limitations",
]

_FIELD_GUIDANCE = {
    "takeaway": "2-4 concise sentences for a result card: what was studied and the main reported finding.",
    "clinical_question": "What did the researchers investigate?",
    "study_design": "The study design as reported (e.g. RCT, systematic review, cohort study).",
    "population": "Relevant participant characteristics when reported.",
    "intervention": "The intervention or exposure evaluated.",
    "comparator": "The comparator, where applicable.",
    "key_outcomes": "What outcomes were measured?",
    "main_findings": "Concise summary of reported results. Include numbers ONLY if they appear verbatim in the source text.",
    "clinical_takeaways": "Potential relevance to physical therapy practice, without prescriptive medical advice.",
    "limitations": "Reported limitations and meaningful constraints evident from the source material.",
}

# Gemini's structured-output schema is an OpenAPI-subset dict (uppercase
# type names; no "additionalProperties" key — unknown model output is
# stripped manually below instead).
SUMMARY_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        field: {"type": "STRING", "description": _FIELD_GUIDANCE[field]}
        for field in SUMMARY_FIELDS
    },
    "required": SUMMARY_FIELDS,
}

SYSTEM_PROMPT = """You are a clinical research summarizer for a physical therapist.

You will receive the validated metadata and abstract of ONE peer-reviewed study.
Summarize ONLY what that source material states. Absolute rules:
- Never use outside knowledge, never infer results, methods, sample sizes,
  effect sizes, statistical significance, protocols, or outcomes that are not
  explicitly present in the provided text.
- Include numerical values only when they appear verbatim in the source text.
- When information for a field is unavailable, write exactly:
  "Not reported in available source information."
- Never produce citations, identifiers, or URLs.
- Tone: clinical, neutral, concise, evidence-oriented, non-promotional,
  explicit about uncertainty. Prefer phrasing like "The study reported
  improvement in X compared with Y; applicability should be interpreted in the
  context of the study population, methodology, and reported limitations."
"""


def summary_cache_key(article: Article, model: str = DEFAULT_MODEL) -> str:
    content = "|".join(
        [article.pmid, article.title, article.abstract, PROMPT_VERSION, model]
    )
    return hashlib.sha256(content.encode()).hexdigest()


def _default_client():
    # Require an explicit key source so "no key" is reported before any
    # call, rather than deferring to whatever the SDK does at request time.
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None
    try:
        from google import genai

        return genai.Client(api_key=api_key)
    except Exception:
        return None


# Retried statuses: rate limiting and provider-side capacity/outage. A 400
# (bad request/bad key) or 404 (unknown model) will never succeed on retry,
# so those fail immediately instead of stalling the request for the backoff.
_TRANSIENT_STATUS = (408, 429, 500, 502, 503, 504)
_TRANSIENT_MARKERS = (
    "UNAVAILABLE", "RESOURCE_EXHAUSTED", "DEADLINE_EXCEEDED", "INTERNAL",
    "timed out", "timeout", "Connection", "temporarily",
)
# Two retries after the first attempt, backing off in between.
RETRY_DELAYS = (1.5, 4.0)


def _status_code(exc: Exception):
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    return code if isinstance(code, int) else None


def _is_transient(exc: Exception) -> bool:
    code = _status_code(exc)
    if code is not None:
        return code in _TRANSIENT_STATUS
    text = str(exc)
    return any(marker in text for marker in _TRANSIENT_MARKERS)


def _is_rate_limited(exc: Exception) -> bool:
    return _status_code(exc) == 429 or "RESOURCE_EXHAUSTED" in str(exc)


def _rejects_thinking_config(exc: Exception) -> bool:
    """A model that will not accept an explicit thinking budget answers 400
    INVALID_ARGUMENT — permanent for that model, but fixable by dropping the
    setting rather than by giving up on the summary."""
    return _status_code(exc) == 400 or "INVALID_ARGUMENT" in str(exc)


class _Transient(Exception):
    """Internal marker for a retryable non-exception outcome (e.g. a response
    that came back truncated with finish_reason MAX_TOKENS)."""


class Summarizer:
    def __init__(self, store: Store, client=None, model: str = DEFAULT_MODEL,
                 retry_delays: tuple[float, ...] = RETRY_DELAYS):
        self.store = store
        self.client = client
        self.model = model
        self.retry_delays = retry_delays
        # Some models reject an explicit thinking budget (400 INVALID_ARGUMENT)
        # and must run on their own default. Discovered on first rejection and
        # remembered, so only one article ever pays for the discovery.
        self._send_thinking_config = True

    @property
    def available(self) -> bool:
        return self.client is not None

    def summarize(self, article: Article, evidence_class: str) -> dict:
        """Returns {"status": ..., "summary": {...}?}. Statuses:
        ok | no_abstract | no_api_key | error. Never raises."""
        if not article.abstract.strip():
            return {"status": "no_abstract"}

        key = summary_cache_key(article, model=self.model)
        cached = self.store.get_summary(article.pmid, cache_key=key)
        if cached is not None:
            return {"status": "ok", "summary": cached}

        if self.client is None:
            return {"status": "no_api_key"}

        source_material = {
            "title": article.title,
            "abstract": article.abstract,
            "journal": article.journal,
            "year": article.year,
            "publication_types": article.publication_types,
            "evidence_classification": evidence_class,
        }
        summary, failure = self._generate_with_retry(source_material)
        if summary is None:
            return {"status": failure}

        self.store.save_summary(article.pmid, cache_key=key, model=self.model, data=summary)
        return {"status": "ok", "summary": summary}

    def _generate_with_retry(self, source_material: dict) -> tuple[dict | None, str]:
        """One grounded generation attempt per pass, retrying only outcomes
        that a later attempt could plausibly fix. On failure returns
        (None, status) — an unavailable summary never blocks the validated
        record itself."""
        failure = "error"
        for attempt in range(len(self.retry_delays) + 1):
            try:
                return self._generate(source_material), "ok"
            except _Transient:
                pass
            except Exception as exc:
                if _rejects_thinking_config(exc) and self._send_thinking_config:
                    # Not a real failure: this model runs on its own thinking
                    # default. Drop the setting and retry immediately.
                    self._send_thinking_config = False
                    continue
                if _is_rate_limited(exc):
                    failure = "rate_limited"
                elif not _is_transient(exc):
                    return None, "error"
            if attempt < len(self.retry_delays):
                time.sleep(self.retry_delays[attempt])
        return None, failure

    def _generate(self, source_material: dict) -> dict:
        """Raises on failure: `_Transient` for a retryable outcome, anything
        else for a permanent one. Returns the schema-filtered summary."""
        from google.genai import types

        response = self.client.models.generate_content(
            model=self.model,
            # No `tools` are configured — the model has no search,
            # browsing, or function-calling capability whatsoever.
            contents=[
                "Source material (the ONLY permitted grounding):\n\n"
                + json.dumps(source_material, ensure_ascii=False, indent=2)
            ],
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=SUMMARY_SCHEMA,
                temperature=0.0,
                max_output_tokens=4096,
                http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS),
                # Reasoning tokens are charged against max_output_tokens on
                # a thinking model, and a long abstract could spend nearly
                # the whole budget thinking — leaving the JSON answer
                # truncated (finish_reason MAX_TOKENS). Extracting fields
                # from supplied source text at temperature 0 needs no
                # reasoning, so the budget funds the answer instead.
                thinking_config=(
                    types.ThinkingConfig(thinking_budget=0)
                    if self._send_thinking_config else None
                ),
            ),
        )
        candidates = response.candidates or []
        finish_reason = candidates[0].finish_reason if candidates else None
        reason_name = getattr(finish_reason, "name", finish_reason)
        if finish_reason is not None and reason_name != "STOP":
            # Truncated or filtered output is never shown as a summary; a
            # fresh attempt is worth one shot before giving up.
            raise _Transient(f"finish_reason={reason_name}")
        raw = json.loads(response.text)
        # Keep only schema fields — the LLM never contributes identifiers.
        return {f: str(raw[f]) for f in SUMMARY_FIELDS}


def build_summarizer(store: Store, model: str = DEFAULT_MODEL) -> Summarizer:
    return Summarizer(store, client=_default_client(), model=model)
