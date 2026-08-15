"""Per-study extraction of the treatments a single study actually reports.

Same hallucination controls as `summarizer.py`, plus one more that matters
here: the model must QUOTE the abstract for every intervention it names, and
`grounding.verify_record` checks those quotes before anything is stored.

One study per call is deliberate. A single call over ten abstracts is cheaper
and reads better, but it can silently attribute study 3's protocol to study 5,
and nothing downstream could detect that. With one abstract per call the model
has no other study's text to confuse it with.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict

from ..evidence.models import Article
from ..store import Store

# Retry/backoff classification is shared with the summarizer on purpose:
# what counts as a transient Gemini failure should have exactly one
# definition in this codebase.
from ..summarizer import (
    DEFAULT_MODEL,
    RETRY_DELAYS,
    _is_rate_limited,
    _is_transient,
    _rejects_thinking_config,
    _Transient,
)
from .grounding import verify_record
from .models import NOT_REPORTED, InterventionRecord

PROMPT_VERSION = "1"

# The SDK sets no request timeout of its own. Measured on 2026-08-15: typical
# extractions return in ~1.2s, but one call hung for 81.8s and dragged a
# ten-study panel out to nearly three minutes. A bounded timeout turns that
# stall into a fast, retryable failure.
REQUEST_TIMEOUT_MS = 25_000

# A study rarely evaluates more than a handful of arms; the cap keeps one
# malformed response from flooding a method card.
MAX_INTERVENTIONS = 4

_INTERVENTION_PROPERTIES = {
    "name": {
        "type": "STRING",
        "description": (
            "Short clinical name of the treatment, 2-5 words, as the study "
            "calls it. Example: 'eccentric loading', 'pelvic floor muscle "
            "training'. No sentences."
        ),
    },
    "evidence_spans": {
        "type": "ARRAY",
        "items": {"type": "STRING"},
        "description": (
            "1-4 passages copied EXACTLY, character for character, from the "
            "abstract. Include every sentence you drew a number from. If you "
            "cannot copy a supporting passage, do not report the intervention."
        ),
    },
    "dosage": {
        "type": "STRING",
        "description": (
            "Sets, repetitions, load, intensity and frequency as reported. "
            "Every number must appear in evidence_spans."
        ),
    },
    "duration": {
        "type": "STRING",
        "description": "Total programme length as reported (e.g. '12 weeks').",
    },
    "reported_effect": {
        "type": "STRING",
        "description": (
            "What the study reported for this intervention, neutrally. "
            "Numbers only if they appear in evidence_spans."
        ),
    },
    "population": {
        "type": "STRING",
        "description": "Who received it, as reported.",
    },
}

EXTRACTION_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "is_treatment_study": {
            "type": "BOOLEAN",
            "description": (
                "True only if this study evaluates or reviews a treatment, "
                "intervention or exercise. False for prevalence, diagnostic, "
                "prognostic or measurement-property studies."
            ),
        },
        "interventions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": _INTERVENTION_PROPERTIES,
                "required": list(_INTERVENTION_PROPERTIES),
            },
        },
    },
    "required": ["is_treatment_study", "interventions"],
}

SYSTEM_PROMPT = f"""You are extracting treatment protocols for a physical therapist.

You will receive the validated metadata and abstract of ONE peer-reviewed
study. Report ONLY the treatments that this abstract states were delivered or
reviewed. Absolute rules:
- Never use outside knowledge. Never infer a dose, frequency, duration or
  result that is not written in the provided abstract.
- For every intervention, copy 1-4 passages from the abstract into
  evidence_spans EXACTLY as written. Do not paraphrase, correct or shorten
  them. If you cannot copy a supporting passage, omit the intervention.
- Every number you write anywhere must also appear inside evidence_spans.
- When the abstract does not report a field, write exactly:
  "{NOT_REPORTED}"
- Report the comparator arm as its own intervention only if the abstract
  describes it as an active treatment (not 'usual care', 'no treatment',
  'placebo', or 'waiting list').
- Never produce citations, identifiers, PMIDs, DOIs or URLs.
"""


def protocol_cache_key(article: Article, model: str = DEFAULT_MODEL) -> str:
    content = "|".join(
        [article.pmid, article.title, article.abstract, PROMPT_VERSION, model]
    )
    return hashlib.sha256(content.encode()).hexdigest()


def _default_client():
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None
    try:
        from google import genai

        return genai.Client(api_key=api_key)
    except Exception:
        return None


class ProtocolExtractor:
    def __init__(
        self,
        store: Store,
        client=None,
        model: str = DEFAULT_MODEL,
        retry_delays: tuple[float, ...] = RETRY_DELAYS,
    ):
        self.store = store
        self.client = client
        self.model = model
        self.retry_delays = retry_delays
        self._send_thinking_config = True

    @property
    def available(self) -> bool:
        return self.client is not None

    def extract(self, article: Article, evidence_class: str) -> dict:
        """Returns {"status": ..., "records": [InterventionRecord]}.
        Statuses: ok | no_abstract | no_api_key | rate_limited | error.
        Never raises."""
        if not article.abstract.strip():
            return {"status": "no_abstract", "records": []}

        key = protocol_cache_key(article, model=self.model)
        cached = self.store.get_protocol(article.pmid, cache_key=key)
        if cached is not None:
            return {
                "status": "ok",
                "records": [InterventionRecord(**row) for row in cached],
            }

        if self.client is None:
            return {"status": "no_api_key", "records": []}

        source_material = {
            "title": article.title,
            "abstract": article.abstract,
            "journal": article.journal,
            "year": article.year,
            "publication_types": article.publication_types,
            "evidence_classification": evidence_class,
        }
        payload, failure = self._generate_with_retry(source_material)
        if payload is None:
            return {"status": failure, "records": []}

        records = self._verify(payload, article)
        self.store.save_protocol(
            article.pmid, cache_key=key, model=self.model,
            data=[asdict(r) for r in records],
        )
        return {"status": "ok", "records": records}

    def _verify(self, payload: dict, article: Article) -> list[InterventionRecord]:
        """Every extraction passes the deterministic verifier; anything that
        cannot show its working in the abstract is discarded here, before it
        is cached or displayed."""
        if not payload.get("is_treatment_study"):
            return []
        records = []
        for raw in (payload.get("interventions") or [])[:MAX_INTERVENTIONS]:
            if not isinstance(raw, dict):
                continue
            record = verify_record(raw, article.abstract, pmid=article.pmid)
            if record is not None:
                records.append(record)
        return records

    def _generate_with_retry(self, source_material: dict) -> tuple[dict | None, str]:
        failure = "error"
        attempt = 0
        while attempt <= len(self.retry_delays):
            # Capture what THIS attempt sent, not what the flag says now.
            # Studies are extracted in parallel, so several workers hit the
            # model's 400 for thinking_budget at once: the first flips the
            # flag, and reading the flag afterwards would tell every other
            # worker "you didn't send it", turning a recoverable rejection
            # into a permanent error for those studies.
            sent_thinking_config = self._send_thinking_config
            try:
                return self._generate(source_material), "ok"
            except _Transient:
                pass
            except Exception as exc:
                if _rejects_thinking_config(exc) and sent_thinking_config:
                    # Not a failed attempt — the model simply will not accept
                    # an explicit thinking budget. Discovering that must not
                    # spend the retry budget the real transient failures need,
                    # so this pass is not counted.
                    self._send_thinking_config = False
                    continue
                if _is_rate_limited(exc):
                    failure = "rate_limited"
                elif not _is_transient(exc):
                    return None, "error"
            if attempt < len(self.retry_delays):
                time.sleep(self.retry_delays[attempt])
            attempt += 1
        return None, failure

    def _generate(self, source_material: dict) -> dict:
        from google.genai import types

        response = self.client.models.generate_content(
            model=self.model,
            # No `tools` — the model cannot search, browse or call functions.
            contents=[
                "Source material (the ONLY permitted grounding):\n\n"
                + json.dumps(source_material, ensure_ascii=False, indent=2)
            ],
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=EXTRACTION_SCHEMA,
                temperature=0.0,
                max_output_tokens=4096,
                http_options=types.HttpOptions(timeout=REQUEST_TIMEOUT_MS),
                # Copying spans verbatim at temperature 0 needs no reasoning,
                # and reasoning tokens are billed against the output budget —
                # spending them here truncates the JSON on long abstracts.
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
            raise _Transient(f"finish_reason={reason_name}")
        return json.loads(response.text)


def build_extractor(store: Store, model: str = DEFAULT_MODEL) -> ProtocolExtractor:
    return ProtocolExtractor(store, client=_default_client(), model=model)
