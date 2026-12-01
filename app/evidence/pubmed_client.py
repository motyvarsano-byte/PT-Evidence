"""Minimal NCBI E-utilities client for the retrieval spike.

Two calls: esearch (query -> PMIDs, with the 5-year window applied at the
source) and efetch (PMIDs -> parsed Article records). No general web search
ever touches this pipeline.
"""
from __future__ import annotations

import time
from datetime import date, timedelta

import requests

from .models import Article
from .parser import parse_efetch_xml

EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

# Longest pause honoured from a Retry-After header, so a hostile or broken
# value cannot hold a web request open for minutes.
MAX_RETRY_WAIT = 10.0

# Physical-therapy / rehabilitation relevance terms (PRD §3.2 query parsing).
_PT_RELEVANCE_TERMS = [
    '"physical therapy"',
    "physiotherapy",
    "rehabilitation",
    '"exercise therapy"',
    '"physical therapy modalities"',
]


def build_search_term(query: str, pt_relevance: bool = True) -> str:
    query = query.strip()
    if not pt_relevance:
        return query
    clause = " OR ".join(_PT_RELEVANCE_TERMS)
    return f"({query}) AND ({clause})"


def parse_esearch_json(payload: dict) -> list[str]:
    # NCBI reports some failures (rate limit, bad parameters) as a JSON body
    # with an error key rather than an empty idlist. Treating that as "no
    # results" would be cached by the pipeline and shown as an empty search.
    result = payload.get("esearchresult", {})
    error = payload.get("error") or result.get("ERROR")
    if error:
        raise RuntimeError(f"NCBI esearch returned an error: {error}")
    return list(result.get("idlist", []))


def _years_back(now: date, years: int) -> date:
    try:
        return date(now.year - years, now.month, now.day)
    except ValueError:  # Feb 29 minus N years
        return date(now.year - years, now.month, now.day - 1)


def build_esearch_params(
    query: str,
    now: date,
    window_years: int = 5,
    window_days: int | None = None,
    retmax: int = 20,
    pt_relevance: bool = True,
    sort: str = "relevance",
) -> dict:
    """Assemble esearch parameters. The publication-date window is always
    applied at the source (PRD §3.2): rolling `window_years`, or `window_days`
    for the recency-driven feed."""
    if window_days is not None:
        mindate = now - timedelta(days=window_days)
    else:
        mindate = _years_back(now, window_years)
    return {
        "db": "pubmed",
        "term": build_search_term(query, pt_relevance=pt_relevance),
        "retmax": str(retmax),
        "retmode": "json",
        "sort": sort,
        "datetype": "pdat",
        "mindate": mindate.strftime("%Y/%m/%d"),
        "maxdate": now.strftime("%Y/%m/%d"),
    }


class PubMedClient:
    def __init__(
        self,
        tool: str = "pt-evidence-spike",
        email: str | None = None,
        api_key: str | None = None,
        base: str = EUTILS_BASE,
        timeout: int = 30,
        max_retries: int = 3,
    ):
        self.tool = tool
        self.email = email
        self.api_key = api_key
        self.base = base
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()

    def _common_params(self) -> dict:
        params = {"tool": self.tool}
        if self.email:
            params["email"] = self.email
        if self.api_key:
            params["api_key"] = self.api_key
        return params

    @staticmethod
    def _retry_wait(response, attempt: int) -> float:
        wait = 0.5 * (attempt + 1)
        retry_after = (getattr(response, "headers", None) or {}).get("Retry-After")
        try:
            wait = max(wait, float(retry_after))
        except (TypeError, ValueError):
            pass
        return min(wait, MAX_RETRY_WAIT)

    def _get(self, endpoint: str, params: dict) -> requests.Response:
        merged = {**self._common_params(), **params}
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                resp = self.session.get(
                    f"{self.base}/{endpoint}", params=merged, timeout=self.timeout
                )
                resp.raise_for_status()
                return resp
            except requests.RequestException as exc:  # transient network/5xx/429
                last_exc = exc
                response = getattr(exc, "response", None)
                status = getattr(response, "status_code", None)
                if status is not None and 400 <= status < 500 and status != 429:
                    break  # a bad request will not succeed on retry
                if attempt < self.max_retries - 1:
                    time.sleep(self._retry_wait(response, attempt))
        raise RuntimeError(f"NCBI {endpoint} failed: {last_exc}")

    def esearch(
        self,
        query: str,
        now: date,
        window_years: int = 5,
        window_days: int | None = None,
        retmax: int = 20,
        pt_relevance: bool = True,
        sort: str = "relevance",
    ) -> list[str]:
        """Return PMIDs for `query`, restricted at source to the rolling window."""
        params = build_esearch_params(
            query,
            now=now,
            window_years=window_years,
            window_days=window_days,
            retmax=retmax,
            pt_relevance=pt_relevance,
            sort=sort,
        )
        return parse_esearch_json(self._get("esearch.fcgi", params).json())

    def efetch(self, pmids: list[str]) -> list[Article]:
        if not pmids:
            return []
        params = {"db": "pubmed", "id": ",".join(pmids), "retmode": "xml"}
        return parse_efetch_xml(self._get("efetch.fcgi", params).content)
