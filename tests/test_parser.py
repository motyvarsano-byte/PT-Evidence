"""RED-first tests for the PubMed efetch XML parser.

Assertions are pinned to a real captured efetch response
(tests/fixtures/efetch_sample.xml) containing five diverse records:

  42445160  Systematic Review  (has abstract, DOI)
  42275424  Randomized Controlled Trial (has abstract, DOI)
  42430686  Editorial          (no abstract)
  41656643  Retracted Publication (has abstract, RetractionIn)
  42454459  Letter             (no abstract)
"""
from pathlib import Path

import pytest

from app.evidence.parser import parse_efetch_xml

FIXTURE = Path(__file__).parent / "fixtures" / "efetch_sample.xml"


@pytest.fixture(scope="module")
def articles():
    return parse_efetch_xml(FIXTURE.read_bytes())


@pytest.fixture(scope="module")
def by_pmid(articles):
    return {a.pmid: a for a in articles}


def test_parses_all_five_records(articles):
    assert len(articles) == 5


def test_systematic_review_core_fields(by_pmid):
    a = by_pmid["42445160"]
    assert a.title.startswith(
        "Electromyographic biofeedback-assisted pelvic floor muscle training"
    )
    assert a.journal == "Frontiers in medicine"
    assert a.journal_iso == "Front Med (Lausanne)"
    assert a.year == 2026
    assert "Systematic Review" in a.publication_types
    assert a.authors[0] == "Jie Liu"
    assert "Jingwen Chen" in a.authors


def test_abstract_is_joined_across_labels_and_inline_markup(by_pmid):
    a = by_pmid["42445160"]
    # Text from the first (BACKGROUND) and last (CONCLUSIONS) labelled parts
    assert "Pelvic floor muscle training (PFMT)" in a.abstract
    assert "quality of life" in a.abstract
    # Inline <i>/<sup> tags must be flattened into text, not dropped or leaked
    assert "1,045" in a.abstract
    assert "<i>" not in a.abstract and "<sup>" not in a.abstract


def test_doi_is_the_article_own_not_a_cited_reference(by_pmid):
    # Trap: a naive .//ArticleId[@IdType='doi'] grabs a reference's DOI.
    # The article's own DOI must come from PubmedData/ArticleIdList or ELocationID.
    assert by_pmid["42445160"].doi == "10.3389/fmed.2026.1789923"
    assert by_pmid["42275424"].doi == "10.1371/journal.pone.0345947"


def test_source_and_url_are_built_programmatically(by_pmid):
    a = by_pmid["42445160"]
    assert a.source == "PubMed"
    assert a.url == "https://pubmed.ncbi.nlm.nih.gov/42445160/"


def test_editorial_has_no_abstract(by_pmid):
    a = by_pmid["42430686"]
    assert a.abstract == ""
    assert a.publication_types == ["Editorial"]


def test_retraction_signals_are_exposed(by_pmid):
    a = by_pmid["41656643"]
    assert "Retracted Publication" in a.publication_types
    assert "RetractionIn" in a.correction_reftypes


def test_letter_has_no_abstract(by_pmid):
    assert by_pmid["42454459"].abstract == ""


def test_medline_date_year_is_extracted():
    # PubDate can carry a free-text MedlineDate instead of a <Year> element.
    xml = b"""<?xml version="1.0"?>
    <PubmedArticleSet><PubmedArticle><MedlineCitation>
      <PMID>99999999</PMID>
      <Article>
        <Journal><Title>Test J</Title>
          <JournalIssue><PubDate><MedlineDate>2021 Jan-Feb</MedlineDate></PubDate></JournalIssue>
        </Journal>
        <ArticleTitle>Year from MedlineDate</ArticleTitle>
      </Article>
    </MedlineCitation></PubmedArticle></PubmedArticleSet>"""
    (article,) = parse_efetch_xml(xml)
    assert article.year == 2021


def test_empty_result_set_returns_empty_list():
    assert parse_efetch_xml(b"<PubmedArticleSet></PubmedArticleSet>") == []


def test_pub_date_from_article_date(by_pmid):
    # ArticleDate (electronic) carries full Y/M/D — the most precise date.
    assert by_pmid["42445160"].pub_date == "2026-06-29"
    assert by_pmid["42275424"].pub_date == "2026-06-11"


def test_pub_date_prefers_article_date_over_pubdate(by_pmid):
    # 42430686 has both ArticleDate 2026-07-10 and PubDate 2026 Aug 11.
    assert by_pmid["42430686"].pub_date == "2026-07-10"


def test_pub_date_falls_back_to_pubdate_month_name(by_pmid):
    # 41656643 has no ArticleDate; PubDate is Year=2026 Month=Feb (no day).
    assert by_pmid["41656643"].pub_date == "2026-02-01"


def test_pub_date_from_medline_date_year_only():
    xml = b"""<?xml version="1.0"?>
    <PubmedArticleSet><PubmedArticle><MedlineCitation>
      <PMID>99999999</PMID>
      <Article>
        <Journal><Title>Test J</Title>
          <JournalIssue><PubDate><MedlineDate>2021 Jan-Feb</MedlineDate></PubDate></JournalIssue>
        </Journal>
        <ArticleTitle>Year from MedlineDate</ArticleTitle>
      </Article>
    </MedlineCitation></PubmedArticle></PubmedArticleSet>"""
    (article,) = parse_efetch_xml(xml)
    assert article.pub_date == "2021-01-01"
