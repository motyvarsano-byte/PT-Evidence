"""RED-first tests for the deterministic parts of the PubMed client:
query building (PT-relevance expansion), esearch parameter assembly, and
esearch JSON parsing.

The HTTP methods themselves are exercised by the live E2E script, not here.
"""
from datetime import date

from app.evidence.pubmed_client import (
    build_esearch_params,
    build_search_term,
    parse_esearch_json,
)


def test_build_search_term_adds_pt_relevance_clause():
    term = build_search_term("frozen shoulder exercise")
    assert "frozen shoulder exercise" in term
    assert "physiotherapy" in term.lower()
    assert "rehabilitation" in term.lower()
    # original query is grouped so the relevance clause ANDs against the whole
    assert term.startswith("(frozen shoulder exercise)")
    assert " AND (" in term


def test_build_search_term_can_disable_pt_relevance():
    term = build_search_term("frozen shoulder exercise", pt_relevance=False)
    assert term == "frozen shoulder exercise"


def test_parse_esearch_json_extracts_idlist():
    payload = {"esearchresult": {"count": "2", "idlist": ["111", "222"]}}
    assert parse_esearch_json(payload) == ["111", "222"]


def test_parse_esearch_json_handles_empty():
    payload = {"esearchresult": {"count": "0", "idlist": []}}
    assert parse_esearch_json(payload) == []


def test_parse_esearch_json_handles_missing_keys():
    assert parse_esearch_json({}) == []


def test_esearch_params_default_five_year_relevance_window():
    params = build_esearch_params("knee pain", now=date(2026, 7, 18))
    assert params["db"] == "pubmed"
    assert params["sort"] == "relevance"
    assert params["datetype"] == "pdat"
    assert params["mindate"] == "2021/07/18"
    assert params["maxdate"] == "2026/07/18"
    assert "knee pain" in params["term"]


def test_esearch_params_feed_mode_uses_days_window_and_date_sort():
    params = build_esearch_params(
        "knee pain", now=date(2026, 7, 18), window_days=180, sort="date"
    )
    assert params["sort"] == "date"
    assert params["mindate"] == "2026/01/19"
    assert params["maxdate"] == "2026/07/18"


def test_esearch_params_leap_day_window_start_is_valid():
    # 2024-02-29 minus 5 years must not crash on the nonexistent 2019-02-29.
    params = build_esearch_params("knee pain", now=date(2024, 2, 29))
    assert params["mindate"] == "2019/02/28"
