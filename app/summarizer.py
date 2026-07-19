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

from .evidence.models import Article
from .store import Store

DEFAULT_MODEL = os.environ.get("PT_EVIDENCE_MODEL", "gemini-2.5-pro")
PROMPT_VERSION = "1"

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
    try:
        import anthropic

        client = anthropic.Anthropic()
        # The SDK only validates credentials at request time; require an
        # explicit key source so "no key" is reported before any call.
        if not (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")):
            return None
        return client
    except Exception:
        return None


class Summarizer:
    def __init__(self, store: Store, client=None, model: str = DEFAULT_MODEL):
        self.store = store
        self.client = client
        self.model = model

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
        try:
            response = self.client.messages.create(
                model=self.model,
                max_tokens=4096,
                system=SYSTEM_PROMPT,
                output_config={
                    "format": {"type": "json_schema", "schema": SUMMARY_SCHEMA}
                },
                messages=[
                    {
                        "role": "user",
                        "content": (
                            "Source material (the ONLY permitted grounding):\n\n"
                            + json.dumps(source_material, ensure_ascii=False, indent=2)
                        ),
                    }
                ],
            )
            if getattr(response, "stop_reason", None) != "end_turn":
                return {"status": "error"}
            text = next(b.text for b in response.content if b.type == "text")
            raw = json.loads(text)
            # Keep only schema fields — the LLM never contributes identifiers.
            summary = {f: str(raw[f]) for f in SUMMARY_FIELDS}
        except Exception:
            return {"status": "error"}

        self.store.save_summary(article.pmid, cache_key=key, model=self.model, data=summary)
        return {"status": "ok", "summary": summary}


def build_summarizer(store: Store, model: str = DEFAULT_MODEL) -> Summarizer:
    return Summarizer(store, client=_default_client(), model=model)
