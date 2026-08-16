"""Assemble the treatment-methods panel from validated search results.

Input is whatever the existing search pipeline already judged eligible — this
module never retrieves or validates evidence itself, so it cannot widen the
source policy. It only asks, of studies already on screen: what treatment did
each one actually report, and is there a published figure showing it?
"""
from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from ..evidence.models import Article
from ..evidence.validator import EVIDENCE_RANK
from ..store import Store
from .cluster import GENERIC_EXERCISE, cluster_records
from .models import Figure, InterventionRecord

# Ten studies is roughly where a therapist stops reading and where the
# free Gemini tier stops being generous. Both limits point the same way.
# Twelve studies, not ten: at ten, reserving trial slots pushed the
# systematic reviews out far enough that eccentric loading — the flagship
# treatment for Achilles tendinopathy — vanished from the panel entirely.
# Twelve also stays under the free Gemini tier's 15-requests-per-minute
# ceiling for a cold search, and every study is cached afterwards.
MAX_STUDIES = 12
MAX_WORKERS = 4

# Trials describe what was actually done to patients; reviews summarise
# conclusions. Measured on 2026-08-15: an Achilles-tendinopathy panel built
# from the top ten ranked studies drew only systematic reviews, and every
# single dosage came back "not reported" — the ranking was selecting exactly
# the studies least likely to state a protocol. Reserving slots for trials
# fixes the input, without weakening any evidence rule: trials come from the
# same validated result set and are still shown with their own rank.
TRIAL_CLASSES = frozenset({"Randomized Controlled Trial", "Controlled Clinical Trial"})
MIN_TRIALS = 6
# Figures cost two network calls each (search + license), so only the
# strongest methods get one.
MAX_FIGURE_LOOKUPS = 4
MAX_METHODS = 8


def figure_cache_key(pathology: str, method: str) -> str:
    content = f"{pathology.strip().casefold()}|{method.strip().casefold()}"
    return hashlib.sha256(content.encode()).hexdigest()


def _rank_of(evidence_class: str) -> int:
    return EVIDENCE_RANK.get(evidence_class, 99)


def select_studies(
    pairs: list[tuple[Article, str]],
    limit: int = MAX_STUDIES,
    min_trials: int = MIN_TRIALS,
) -> list[tuple[Article, str]]:
    """Which studies to read protocols from.

    Follows the pipeline's ranking, but reserves slots for trials so the
    panel is not built entirely from reviews that state no protocol. Nothing
    outside the validated result set can enter here."""
    usable = [(a, ec) for a, ec in pairs if a.abstract.strip()]
    order = {a.pmid: i for i, (a, _) in enumerate(usable)}

    chosen: list[tuple[Article, str]] = []
    seen: set[str] = set()
    for pair in (p for p in usable if p[1] in TRIAL_CLASSES):
        if len(chosen) >= min_trials:
            break
        chosen.append(pair)
        seen.add(pair[0].pmid)
    for pair in usable:
        if len(chosen) >= limit:
            break
        if pair[0].pmid not in seen:
            chosen.append(pair)
            seen.add(pair[0].pmid)

    chosen.sort(key=lambda p: order[p[0].pmid])
    return chosen[:limit]


def _extract_all(extractor, pairs: list[tuple[Article, str]]) -> tuple[list, set[str]]:
    """One grounded extraction per study, in parallel. Statuses are collected
    so the UI can tell "no treatments reported" apart from "AI unavailable"."""
    records: list[InterventionRecord] = []
    statuses: set[str] = set()
    if not pairs:
        return records, statuses

    def run(pair):
        article, evidence_class = pair
        return extractor.extract(article, evidence_class)

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
        for result in pool.map(run, pairs):
            statuses.add(result["status"])
            records.extend(result["records"])
    return records, statuses


def _attach_figure(store: Store, figure_source, pathology: str, method,
                   result_pmids: set[str], used_source_ids: set[str]) -> None:
    """Look up one figure, preferring the cache. A `None` outcome is cached
    too — "no qualifying figure exists" is a real answer worth remembering."""
    key = figure_cache_key(pathology, method.name)
    cached = store.get_figure(key)
    if cached is not None:
        figure = Figure(**cached[0]) if cached[0] else None
        # The same figure under two headings reads as if the app picked a
        # stock image, which is exactly the impression this feature must not
        # give. One method keeps it; the other shows none. Applies whether
        # the figure is a PMC id or a Wikimedia file title — both live in
        # `source_id`.
        method.figure = None if (figure and figure.source_id in used_source_ids) else figure
        if method.figure:
            used_source_ids.add(method.figure.source_id)
        return
    try:
        figure = figure_source.find_figure(
            pathology,
            method.name,
            result_pmids,
            # The studies' own wording is a better match key than our tidied
            # heading: "extracorporeal shockwave therapy" finds the figure
            # that "Shockwave therapy" alone would miss.
            source_names=[r.name for r in method.records],
            exclude_ids=set(used_source_ids),
        )
    except Exception:
        # No source could answer. Show no figure, but do NOT record that as
        # "no figure exists" — a rate-limited minute would otherwise hide a
        # real illustration until the cache expired a month later.
        method.figure = None
        return
    method.figure = figure
    if figure:
        used_source_ids.add(figure.source_id)
    store.save_figure(key, asdict(figure) if figure else None)


def _serialize(method, articles: dict[str, tuple[Article, str]]) -> dict:
    rows, mix = [], {}
    for record in method.records:
        article, evidence_class = articles[record.pmid]
        mix[evidence_class] = mix.get(evidence_class, 0) + 1
        rows.append({
            "pmid": record.pmid,
            "title": article.title,
            "journal": article.journal or article.journal_iso,
            "year": article.year,
            "evidence_class": evidence_class,
            "url": article.url,
            "dosage": record.dosage,
            "duration": record.duration,
            "reported_effect": record.reported_effect,
            "population": record.population,
            "evidence_spans": record.evidence_spans,
            "dropped_fields": record.dropped_fields,
        })
    rows.sort(key=lambda r: (_rank_of(r["evidence_class"]), -(r["year"] or 0)))
    return {
        "name": method.name,
        "study_count": len(rows),
        "evidence_mix": mix,
        "top_rank": min((_rank_of(r["evidence_class"]) for r in rows), default=99),
        "rows": rows,
        "figure": asdict(method.figure) if method.figure else None,
    }


def _methods_for(store: Store, extractor, pairs: list[tuple[Article, str]]):
    """The clustered methods for a query, and the article map behind them.

    Cheap to call twice: every extraction is cached per study, so the figure
    endpoint rebuilds the same methods without a single model call."""
    usable = select_studies(pairs)
    articles = {a.pmid: (a, ec) for a, ec in usable}
    records, statuses = _extract_all(extractor, usable)
    if not records:
        return [], articles, statuses, usable

    methods = cluster_records(records)
    methods.sort(
        key=lambda m: (
            # "They exercised, but the abstract does not say how" is real
            # evidence but not an actionable method — it goes last whatever
            # its studies' rank.
            m.name == GENERIC_EXERCISE,
            min(_rank_of(articles[r.pmid][1]) for r in m.records),
            -len(m.records),
            m.name,
        )
    )
    return methods[:MAX_METHODS], articles, statuses, usable


def figure_for_method(
    store: Store,
    extractor,
    figure_source,
    pairs: list[tuple[Article, str]],
    query: str,
    method_name: str,
) -> dict | None:
    """One method's figure, looked up on its own.

    Figures live behind their own request because Open-i is the least
    reliable dependency in the app: a lookup measured at 79.8s-to-failure
    would otherwise hold the whole evidence panel hostage to a picture."""
    if figure_source is None:
        return None
    methods, articles, _, _ = _methods_for(store, extractor, pairs)
    index = next((i for i, m in enumerate(methods) if m.name == method_name), None)
    if index is None:
        return None

    # Each method is now its own request, so the panel-wide state the
    # single-pass version held in local variables has to be rebuilt here:
    #  - which studies are on screen, so a figure from one of them can be
    #    preferred and labelled as such;
    #  - which figures the higher-ranked methods already claimed, so the
    #    same picture never appears under two headings. Those methods are
    #    requested first and their results are cached, so reading the cache
    #    reproduces exactly what the client is already showing.
    used_source_ids = set()
    for earlier in methods[:index]:
        cached = store.get_figure(figure_cache_key(query, earlier.name))
        if cached is not None and cached[0]:
            used_source_ids.add(cached[0]["source_id"])

    _attach_figure(store, figure_source, query, methods[index],
                   set(articles), used_source_ids)
    method = methods[index]
    return asdict(method.figure) if method.figure else None


def build_panel(
    store: Store,
    extractor,
    figure_source,
    pairs: list[tuple[Article, str]],
    query: str,
) -> dict:
    """Returns the /api/protocol payload. Never raises."""
    methods, articles, statuses, usable = _methods_for(store, extractor, pairs)

    if not methods:
        # Nothing to show — say *why*, so an outage never reads as
        # "the evidence contains no treatments".
        for blocked in ("no_api_key", "rate_limited", "error"):
            if blocked in statuses:
                return _empty(query, len(usable), blocked)
        return _empty(query, len(usable), "no_treatments")

    return {
        "query": query,
        "status": "ok",
        "studies_considered": len(usable),
        # Figures are fetched per method by the client; see figure_for_method.
        "figure_methods": [m.name for m in methods[:MAX_FIGURE_LOOKUPS]],
        "methods": [_serialize(m, articles) for m in methods],
    }


def _empty(query: str, considered: int, status: str) -> dict:
    return {
        "query": query,
        "status": status,
        "studies_considered": considered,
        "figure_methods": [],
        "methods": [],
    }
