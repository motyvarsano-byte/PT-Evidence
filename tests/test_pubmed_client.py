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
