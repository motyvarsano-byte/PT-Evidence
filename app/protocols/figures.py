"""Step-by-step treatment figures from PMC, via NLM's Open-i service.

Approved-source policy (PRD §3.3 Rule A) applies to pictures exactly as it
does to text: the only images this app will ever show are figures published
inside PMC articles, retrieved through an NLM service, displayed with the
source caption verbatim and a link to the article. Nothing is generated,
composited, redrawn or sourced from the open web.

Measured on 2026-08-15 against the live service, and the design follows from
the measurements:

- Open-i returns `pmid` next to `pmcid`, so matching a figure to a study
  already on screen needs no extra `elink` call.
- Captions arrive with `<b>` search-highlight tags. They are stripped; the
  wording is never otherwise altered.
- Open-i publishes no license field, and the PMC OA service reports
  `license="none"` for a good share of PMC figures. A license is therefore
  shown only when it was actually verified — never assumed.
- Captions with explicit step markers are a small minority, so candidates are
  fetched in bulk and ranked rather than taken from the top of the list.
- The service rate-limits rapid sequential calls, so requests are throttled
  and retried, and any failure degrades to "no figure".
"""
from __future__ import annotations

import re
import threading
import time
import urllib.parse

import requests

from .grounding import normalize
from .models import Figure

OPENI_BASE = "https://openi.nlm.nih.gov"
IMAGE_BASE = OPENI_BASE
PMC_ARTICLE_BASE = "https://www.ncbi.nlm.nih.gov/pmc/articles/"
OA_SERVICE = "https://www.ncbi.nlm.nih.gov/pmc/utils/oa/oa.fcgi"

CANDIDATE_COUNT = 30
# License lookups cost a request each, so only the strongest candidates are
# checked; the bonus only ever breaks ties between figures already qualified.
LICENSE_LOOKUPS = 2

# Measured on 2026-08-15: when Open-i is rate-limiting, a lookup at the
# original 25s/3-attempt settings took 79.8s to fail, and four of those ran
# the whole panel out to 323s — for pictures, while the evidence itself was
# ready in 5.6s. Fail fast instead; the panel no longer waits for figures.
DEFAULT_TIMEOUT = 12
DEFAULT_RETRIES = 1

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")

_STEP_RE = re.compile(
    r"(\bstep\s*\d|\bstage\s*\d|\bphase\s*\d|\bposition\s*\d|"
    r"\(\s*[a-f]\s*\)|\bpanel\s*[a-f]\b)",
    re.I,
)

# Vocabulary that makes a figure plausibly an illustration of a treatment.
_TREATMENT_TERMS = (
    "exercise", "exercises", "training", "protocol", "position", "positions",
    "technique", "stretch", "stretching", "posture", "manoeuvre", "maneuver",
    "movement", "rehabilitation", "physiotherapy", "physical therapy", "drill",
    "contraction", "squat", "bridge", "bridging", "lunge", "heel raise",
    "mobilisation", "mobilization", "manipulation", "taping", "biofeedback",
    "therapy session", "home programme", "home program", "workout",
)

# Results and imaging artefacts. A forest plot shown under a "step-by-step"
# heading would misrepresent the source far more badly than showing nothing,
# so any of these vetoes the figure outright.
_VETO_TERMS = (
    "forest plot", "funnel plot", "consort", "prisma", "flow chart",
    "flowchart", "flow diagram", "risk of bias", "boxplot", "box plot",
    "histogram", "scatter plot", "scatterplot", "kaplan", "survival curve",
    "roc curve", "bar chart", "line graph", "western blot", "micrograph",
    "histolog", "immunohisto", "radiograph", "radiographic", "mri",
    "magnetic resonance", "ct scan", "computed tomography", "ultrasonograph",
    "ultrasound image", "sonograph", "study selection", "search strategy",
    "recruitment", "enrolment", "enrollment", "meta-analysis", "funnel",
    # A forest plot does not have to call itself one. Caught in the browser
    # on 2026-08-15: "Standardised mean differences for outcomes of pain &
    # function following intervention with exercise modalities" sailed past
    # every term above and was shown as an illustration of eccentric
    # loading. Statistical vocabulary in a caption means the figure reports
    # results, whatever it is named.
    "mean difference", "confidence interval", "95% ci", "odds ratio",
    "risk ratio", "hazard ratio", "effect size", "pooled", "heterogeneity",
    "subgroup analysis", "sensitivity analysis", "sucra", "network meta",
    "p value", "p-value", "regression", "correlation", "roc analysis",
    # Caught live 2026-08-16: a results bar chart captioned "Summary of
    # incontinence outcomes for different combinations of physical
    # therapy... statistically significant (black) and non-significant
    # (grey) measures" named no chart-type word already on this list.
    "statistically significant", "non-significant", "summary of outcomes",
    "number of positive",
    # Administrative figures that mention a "protocol" and would otherwise
    # score as treatment vocabulary.
    "flow_", "funding", "ethics approval", "trial registration",
)

class FigureLookupError(RuntimeError):
    """The service could not be reached or answered.

    Distinct from "searched successfully, nothing qualified" — the caller
    caches the second outcome for a month and must not cache the first, or a
    single Open-i rate-limit would hide a figure until next month."""


# Words too generic to prove a figure is about a particular treatment.
_GENERIC_TOKENS = frozenset({
    "therapy", "therapies", "therapeutic", "exercise", "exercises",
    "training", "program", "programme", "rehabilitation", "rehab",
    "treatment", "treatments", "intervention", "interventions", "care",
    "usual", "standard", "unspecified", "general", "daily", "weekly",
    "group", "groups", "protocol", "physiotherapy", "management",
    "conservative", "supervised", "based", "with", "and", "for", "the",
})

SCORE_IN_RESULT_SET = 100
SCORE_HAS_STEPS = 50
SCORE_TREATMENT_VOCAB = 20
SCORE_OPEN_LICENSE = 10


def clean_caption(raw: str | None) -> str:
    """Strip Open-i's search-highlight markup and collapse whitespace.

    Nothing else is changed: the caption a clinician reads is the caption the
    journal published, which is the only way they can judge whether the
    figure actually shows what the panel claims."""
    if not raw:
        return ""
    return _WS_RE.sub(" ", _TAG_RE.sub("", str(raw))).strip()


def has_step_markers(caption: str) -> bool:
    return bool(_STEP_RE.search(caption or ""))


def _has_any(caption: str, terms) -> bool:
    lowered = (caption or "").casefold()
    return any(term in lowered for term in terms)


def topic_terms(names: list[str]) -> set[str]:
    """Words that a figure about *this* method must actually mention.

    Built from the wording the studies themselves used, so "extracorporeal
    shockwave therapy" contributes 'extracorporeal' and 'shockwave'; generic
    scaffolding like 'therapy' or 'programme' would match anything and is
    dropped.

    Deliberately excludes the pathology. Live run on 2026-08-15: allowing
    'achilles' to satisfy the gate let a bridging-exercise photograph — from
    a genuine Achilles paper — appear under the heading "Education / advice".
    Being about the right body part is not being about the right treatment.
    """
    terms = set()
    for text in names:
        for token in normalize(text).split():
            if len(token) >= 4 and token not in _GENERIC_TOKENS:
                terms.add(token)
    return terms


def score_item(
    raw: dict,
    result_pmids: set[str] | None = None,
    required_terms: set[str] | None = None,
) -> int | None:
    """Rank one Open-i result, or None when it must not be shown at all.

    Three hard gates come before any ranking: a usable image, a caption that
    reads like a treatment illustration rather than a results figure, and —
    when the caller supplies topic terms — evidence that the figure is about
    this method at all. Without that third gate a text search for
    "corticosteroid injection achilles tendinopathy" happily returns a
    bridging-exercise photograph, which is a picture of the wrong treatment.
    """
    caption = clean_caption((raw.get("image") or {}).get("caption"))
    if not raw.get("imgLarge") or not caption:
        return None
    if _has_any(caption, _VETO_TERMS):
        return None

    if required_terms:
        haystack = f"{caption} {raw.get('title') or ''}"
        if not _has_any(haystack, required_terms):
            return None

    steps = has_step_markers(caption)
    vocab = _has_any(caption, _TREATMENT_TERMS)
    if not (steps or vocab):
        return None

    score = 0
    if result_pmids and str(raw.get("pmid") or "") in result_pmids:
        score += SCORE_IN_RESULT_SET
    if steps:
        score += SCORE_HAS_STEPS
    if vocab:
        score += SCORE_TREATMENT_VOCAB
    return score


def _to_figure(raw: dict, result_pmids: set[str], license_value: str | None) -> Figure:
    pmcid = str(raw.get("pmcid") or "")
    caption = clean_caption((raw.get("image") or {}).get("caption"))
    return Figure(
        source_id=pmcid,
        image_url=f"{IMAGE_BASE}{raw.get('imgLarge')}",
        caption=caption,
        article_url=f"{PMC_ARTICLE_BASE}PMC{pmcid}",
        license=license_value,
        from_result_set=str(raw.get("pmid") or "") in result_pmids,
        has_steps=has_step_markers(caption),
        is_academic=True,
        source_name="PMC",
    )


def _declared_license(value: str | None) -> str | None:
    """PMC reports `license="none"` for articles with no machine-readable
    open license. Only a real license is ever displayed."""
    if not value:
        return None
    cleaned = str(value).strip()
    return None if cleaned.lower() in {"", "none", "?"} else cleaned


def select_figure(
    items: list[dict],
    result_pmids: set[str] | None = None,
    license_for=None,
    required_terms: set[str] | None = None,
    exclude_ids: set[str] | None = None,
) -> Figure | None:
    """Best qualifying figure, or None. Never returns a disqualified figure."""
    result_pmids = result_pmids or set()
    exclude_ids = exclude_ids or set()
    scored = []
    for raw in items or []:
        if str(raw.get("pmcid") or "") in exclude_ids:
            continue
        score = score_item(raw, result_pmids, required_terms)
        if score is not None:
            scored.append((score, raw))
    if not scored:
        return None

    scored.sort(key=lambda pair: -pair[0])

    licenses: dict[int, str | None] = {}
    if license_for is not None:
        for index, (score, raw) in enumerate(scored[:LICENSE_LOOKUPS]):
            try:
                value = _declared_license(license_for(str(raw.get("pmcid") or "")))
            except Exception:
                value = None
            licenses[index] = value
            if value:
                scored[index] = (score + SCORE_OPEN_LICENSE, raw)
        # Re-rank so a verified open license can break a tie, keeping each
        # candidate's already-fetched license with it.
        order = sorted(range(len(scored)), key=lambda i: -scored[i][0])
        scored = [scored[i] for i in order]
        licenses = {new: licenses.get(old) for new, old in enumerate(order)}

    return _to_figure(scored[0][1], result_pmids, licenses.get(0))


class OpenIFigureSource:
    """Throttled Open-i client. Every failure degrades to "no figure"."""

    def __init__(
        self,
        session=None,
        min_interval: float = 1.2,
        timeout: int = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_RETRIES,
    ):
        self.session = session or requests.Session()
        self.min_interval = min_interval
        self.timeout = timeout
        self.max_retries = max_retries
        self._lock = threading.Lock()
        self._last_call = 0.0

    def _throttled_get(self, url: str):
        """NLM rate-limits rapid sequential calls (observed as timeouts and
        dropped connections), so calls are spaced and briefly retried."""
        last_exc = None
        for attempt in range(self.max_retries + 1):
            with self._lock:
                wait = self.min_interval - (time.monotonic() - self._last_call)
                if wait > 0:
                    time.sleep(wait)
                self._last_call = time.monotonic()
            try:
                response = self.session.get(url, timeout=self.timeout)
                response.raise_for_status()
                return response
            except Exception as exc:
                last_exc = exc
                if attempt < self.max_retries:
                    time.sleep(1.0 * (attempt + 1))
        raise RuntimeError(f"Open-i request failed: {last_exc}")

    def search(self, query: str, count: int = CANDIDATE_COUNT) -> list[dict]:
        """Raises FigureLookupError if the service could not be queried."""
        url = (
            f"{OPENI_BASE}/api/search?query={urllib.parse.quote(query)}"
            f"&coll=pmc&m=1&n={count}"
        )
        try:
            return self._throttled_get(url).json().get("list", []) or []
        except Exception as exc:
            raise FigureLookupError(str(exc)) from exc

    def license_for(self, pmcid: str) -> str | None:
        if not pmcid:
            return None
        try:
            body = self._throttled_get(f"{OA_SERVICE}?id=PMC{pmcid}").text
        except Exception:
            return None
        match = re.search(r'license="([^"]*)"', body)
        return match.group(1) if match else None

    def find_figure(
        self,
        pathology: str,
        intervention: str,
        result_pmids: set[str] | None = None,
        source_names: list[str] | None = None,
        exclude_ids: set[str] | None = None,
    ) -> Figure | None:
        """The best qualifying figure, or None when the service answered and
        nothing qualified. Raises FigureLookupError when it did not answer."""
        required = topic_terms(source_names or [intervention])
        if not required:
            # Nothing specific enough to verify the figure is about this
            # method (e.g. the "protocol not specified" bucket). Any picture
            # we chose would be decoration, so there is no picture.
            return None
        items = self.search(f"{intervention} {pathology}".strip())
        if not items:
            return None
        return select_figure(
            items,
            result_pmids,
            license_for=self.license_for,
            required_terms=required,
            exclude_ids=exclude_ids,
        )


class CompositeFigureSource:
    """Tries the primary (academic) figure source first; only when it finds
    nothing does it fall back to a non-academic illustration source.

    A figure counts as "does not exist" — the outcome `service.py` caches
    for a month — only when every source that was actually tried answered.
    If a source could not be reached, that is surfaced as a lookup failure
    (never silently treated as "nothing found"), so a rate-limited PMC
    outage can never be cached as "no illustration exists for this method"
    just because the fallback happened to come up empty too.
    """

    def __init__(self, primary, fallback=None):
        self.primary = primary
        self.fallback = fallback

    def find_figure(
        self,
        pathology: str,
        intervention: str,
        result_pmids: set[str] | None = None,
        source_names: list[str] | None = None,
        exclude_ids: set[str] | None = None,
    ) -> Figure | None:
        primary_failed = False
        try:
            figure = self.primary.find_figure(
                pathology, intervention, result_pmids, source_names, exclude_ids
            )
            if figure is not None:
                return figure
        except Exception:
            primary_failed = True

        if self.fallback is None:
            if primary_failed:
                raise FigureLookupError("primary figure source unavailable")
            return None

        try:
            figure = self.fallback.find_figure(
                pathology, intervention, result_pmids, source_names, exclude_ids
            )
        except Exception as exc:
            raise FigureLookupError(f"figure sources unavailable: {exc}") from exc

        if figure is not None:
            return figure
        if primary_failed:
            raise FigureLookupError(
                "primary figure source unavailable; fallback found nothing"
            )
        return None
