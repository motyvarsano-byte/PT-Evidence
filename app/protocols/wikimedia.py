"""Non-academic illustration fallback via Wikimedia Commons.

Used ONLY when no PMC figure exists for a treatment method — measured
2026-08-15, roughly 1 in 5 methods gets a PMC illustration at all, because
most figures in a paper are results charts, not treatment photographs. Every
figure this module returns has `is_academic=False` and `source_name`
"Wikimedia Commons" set on it (`models.Figure`), so the UI can — and must —
disclose plainly that it is not from a study.

Measured live on 2026-08-16, and the design follows from the measurements:

- Commons search is AND-only. Combining the treatment name with the
  pathology (the way the PMC source does, e.g. "corticosteroid injection
  achilles tendinopathy") collapsed every one of ten test treatments to
  zero results. Searching on the treatment's own wording alone found
  something for 9 of 10. So this source never includes the pathology in
  its query — deliberately, unlike the PMC source.
- Commons is a general media library, not a medical one. A plain search for
  "eccentric loading" returns an engineering paper on the deformation of
  helical springs before anything about exercise. A positive match (the
  treatment's own vocabulary in the filename) is required, and a veto list
  catches other domains that share vocabulary with rehabilitation.
- Results mix file types freely — PDF scans, .webm demonstration clips —
  that this app cannot display as an <img>; only image extensions qualify.
- Some treatments (e.g. "corticosteroid injection") genuinely have no
  Commons photograph — confirmed by inspecting the raw results, not
  assumed: every one of 15 results was a scanned PDF newsletter. No figure
  is shown rather than a bad one, exactly as the PMC source behaves.
"""
from __future__ import annotations

import os
import re
import threading
import time
import urllib.parse

import requests

from .figures import topic_terms
from .grounding import normalize
from .models import Figure

COMMONS_API = "https://commons.wikimedia.org/w/api.php"
COMMONS_FILE_BASE = "https://commons.wikimedia.org/wiki/"
SOURCE_NAME = "Wikimedia Commons"

CANDIDATE_COUNT = 15
DEFAULT_TIMEOUT = 12
DEFAULT_RETRIES = 1

# How many differently-worded searches one figure lookup may try. Measured
# live: a study's own extracted wording ("eccentric rehabilitation
# protocol") rarely matches a Commons file title, while a short common
# phrase ("eccentric exercise") often does — so several phrasings are worth
# trying, but each attempt costs a request, so it is bounded.
MAX_QUERY_ATTEMPTS = 3

# Wikimedia's User-Agent policy (meta.wikimedia.org/wiki/User-Agent_policy)
# rejects unidentified clients outright: confirmed live on 2026-08-16 by
# replaying the exact same request with and without this header — the
# generic `python-requests/...` UA gets 403 Forbidden, an identified one
# gets 200. The same courtesy `PubMedClient` already extends to NCBI.
DEFAULT_USER_AGENT = "pt-evidence/1.0 (contact: " + os.environ.get("PT_EVIDENCE_CONTACT_EMAIL", "contact@example.invalid") + ")"

_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".svg", ".gif", ".webp")

# Antique-book scans get bulk-uploaded to Commons under the book's full
# title as the filename, and a common word in that title (e.g. "eccentric"
# meaning "an odd person") can pass the vocabulary gate by accident. Rather
# than chase every upload bot's naming convention individually, this is a
# general signal: measured against real results, legitimate modern clinical
# photo/diagram titles top out around 93 characters, while a confirmed
# book-title dump ran 177. The cap sits well clear of both.
_MAX_TITLE_LENGTH = 130

_STEP_RE = re.compile(r"(\bstep\s*\d|\(\s*[a-f]\s*\)|\bpanel\s*[a-f]\b)", re.I)

# Domains that share vocabulary with rehabilitation but are not it — caught
# live: "eccentric loading" without this veto surfaced a mechanical-
# engineering paper on helical springs ahead of anything about exercise.
_VETO_TERMS = (
    "spring", "beam", "column", "girder", "bridge", "concrete", "steel",
    "aircraft", "engine", "bearing", "shaft", "railway", "locomotive",
    "turbine", "circuit", "algorithm", "coat of arms", "flag of",
    "logo", "map of", "stamp", "banknote", "coin", "seal of",
    # "Shockwave therapy" names both an orthopedic treatment (ESWT, for
    # tendinopathy) and an unrelated cardiology procedure (for ischaemia).
    # Live finding: a musculoskeletal search returned a cardiac-shockwave
    # photo as its only surviving candidate — the correct orthopedic hit
    # used the abbreviation "ESWT" and never matched the literal word
    # "shockwave" at all, so nothing else was left to outrank the wrong
    # organ. Vetoing the cardiology vocabulary directly is more reliable
    # here than trying to enumerate every clinical abbreviation.
    "cardiac", "cardiology", "myocardial", "coronary", "angina",
    "intracorporeal cardiac",
    # "(IA " marks a book/document scan bulk-uploaded from the Internet
    # Archive. Every one of these encountered while measuring this module
    # was either a scanned historical document (irrelevant regardless of
    # which words it happens to contain) or, once, a photographed page from
    # an 1905 book that used "eccentric" to mean an odd person rather than
    # a training method — "Opie Read in the Ozarks, including many of the
    # rich, rare, quaint, eccentric ... sayings of the natives ...". A
    # clinical vocabulary match cannot be trusted against an antique-book
    # scan, whatever the word.
    "(ia ",
)


class WikimediaLookupError(RuntimeError):
    """The Commons API could not be reached or answered.

    Distinct from "searched successfully, nothing qualified" for the same
    reason as `figures.FigureLookupError`: a rate limit must never be
    mistaken for "no illustration exists"."""


def _clean_title(raw_title: str) -> str:
    """'File:Dry Needling on forearm 2.jpg' -> 'Dry Needling on forearm 2'.

    Used as the caption. Deliberately not the Commons description field:
    those are frequently empty, raw EXIF text, or in another language —
    the filename a contributor chose is the more reliable, readable label.
    """
    title = raw_title
    if title.casefold().startswith("file:"):
        title = title[5:]
    lowered = title.casefold()
    for ext in _IMAGE_EXTENSIONS:
        if lowered.endswith(ext):
            title = title[: -len(ext)]
            break
    return title.strip()


def _is_image_file(title: str) -> bool:
    return title.casefold().endswith(_IMAGE_EXTENSIONS)


def _has_veto(text: str) -> bool:
    lowered = text.casefold()
    return any(term in lowered for term in _VETO_TERMS)


def has_step_markers(text: str) -> bool:
    return bool(_STEP_RE.search(text or ""))


def score_item(raw: dict, required_terms: set[str]) -> int | None:
    """Rank one Commons result, or None when it must not be shown at all."""
    title = raw.get("title") or ""
    if not _is_image_file(title):
        return None
    if len(_clean_title(title)) > _MAX_TITLE_LENGTH:
        return None
    if _has_veto(title):
        return None
    if not raw.get("url"):
        return None
    if not raw.get("license"):
        return None

    haystack = normalize(title)
    matched = sum(1 for term in required_terms if term in haystack)
    if matched == 0:
        return None

    score = matched * 10
    if has_step_markers(title):
        score += 20
    return score


def select_figure(
    items: list[dict],
    required_terms: set[str],
    exclude_ids: set[str] | None = None,
) -> Figure | None:
    """Best qualifying Commons image, or None. Never a disqualified one."""
    exclude_ids = exclude_ids or set()
    scored = []
    for raw in items or []:
        title = raw.get("title") or ""
        if title in exclude_ids:
            continue
        score = score_item(raw, required_terms)
        if score is not None:
            scored.append((score, raw))
    if not scored:
        return None

    scored.sort(key=lambda pair: -pair[0])
    best = scored[0][1]
    title = best["title"]
    display = _clean_title(title)
    return Figure(
        source_id=title,
        image_url=best["url"],
        caption=display,
        article_url=COMMONS_FILE_BASE + urllib.parse.quote(title.replace(" ", "_"), safe=":"),
        license=best.get("license"),
        from_result_set=False,
        has_steps=has_step_markers(title),
        is_academic=False,
        source_name=SOURCE_NAME,
    )


class WikimediaFigureSource:
    """Throttled Wikimedia Commons client.

    Every failure raises `WikimediaLookupError` — never returns `None` for
    a network problem — so a composite source (or the caller) never mistakes
    "could not check" for "confirmed nothing exists"."""

    def __init__(
        self,
        session=None,
        min_interval: float = 0.5,
        timeout: int = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_RETRIES,
        user_agent: str = DEFAULT_USER_AGENT,
    ):
        if session is None:
            session = requests.Session()
            session.headers["User-Agent"] = user_agent
        self.session = session
        self.min_interval = min_interval
        self.timeout = timeout
        self.max_retries = max_retries
        self._lock = threading.Lock()
        self._last_call = 0.0

    def _throttled_get(self, url: str):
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
        raise WikimediaLookupError(f"Wikimedia Commons request failed: {last_exc}")

    def search(self, query: str, count: int = CANDIDATE_COUNT) -> list[dict]:
        """Raises WikimediaLookupError if the API could not be queried."""
        url = (
            f"{COMMONS_API}?action=query&format=json&generator=search"
            f"&gsrnamespace=6&gsrlimit={count}&gsrsearch={urllib.parse.quote(query)}"
            "&prop=imageinfo&iiprop=url|extmetadata&iiurlwidth=600"
        )
        try:
            data = self._throttled_get(url).json()
        except Exception as exc:
            raise WikimediaLookupError(str(exc)) from exc

        pages = (data.get("query") or {}).get("pages") or {}
        results = []
        for page in pages.values():
            info = (page.get("imageinfo") or [{}])[0]
            meta = info.get("extmetadata") or {}
            results.append({
                "title": page.get("title", ""),
                "url": info.get("thumburl") or info.get("url") or "",
                "license": (meta.get("LicenseShortName") or {}).get("value"),
            })
        return results

    def find_figure(
        self,
        pathology: str,
        intervention: str,
        result_pmids: set[str] | None = None,
        source_names: list[str] | None = None,
        exclude_ids: set[str] | None = None,
    ) -> Figure | None:
        """Deliberately searches on the treatment's own wording ONLY — see
        the module docstring for why combining it with the pathology would
        be counterproductive here.

        Tries several phrasings, shortest first (see MAX_QUERY_ATTEMPTS),
        and returns as soon as one finds a qualifying figure. `intervention`
        — the app's own tidied heading — is included as a candidate too,
        but it is not preferred: a canonical label can itself collide with
        an unrelated Commons domain (measured live: "Eccentric loading"
        surfaces mechanical-engineering results before anything clinical,
        while "eccentric exercise" — a study's own, more natural wording —
        does not).
        """
        names = list(source_names or [intervention])
        required = topic_terms(names)
        if not required:
            return None

        seen_keys: set[str] = set()
        deduped: list[str] = []
        for name in [*names, intervention]:
            key = normalize(name)
            if key and key not in seen_keys:
                seen_keys.add(key)
                deduped.append(name)
        candidates = sorted(deduped, key=lambda n: len(n.split()))
        for query in candidates[:MAX_QUERY_ATTEMPTS]:
            items = self.search(query)
            figure = select_figure(items, required, exclude_ids=exclude_ids)
            if figure is not None:
                return figure
        return None
