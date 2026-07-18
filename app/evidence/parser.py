"""Parse NCBI PubMed efetch XML into structured Article records.

The parser only reads structured biomedical metadata from the efetch payload.
It intentionally scopes element lookups to the article's own subtree so that
DOIs/IDs belonging to *cited references* never leak into the record.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .models import Article

_YEAR_RE = re.compile(r"(18|19|20)\d{2}")


def parse_efetch_xml(xml_bytes: bytes) -> list[Article]:
    root = ET.fromstring(xml_bytes)
    return [_parse_article(node) for node in root.findall(".//PubmedArticle")]


def _parse_article(node: ET.Element) -> Article:
    citation = node.find("./MedlineCitation")
    article_el = citation.find("./Article") if citation is not None else None

    pmid = citation.findtext("./PMID") if citation is not None else None

    return Article(
        pmid=(pmid or "").strip(),
        title=_text(article_el, "./ArticleTitle"),
        abstract=_abstract(article_el),
        journal=_text(article_el, "./Journal/Title"),
        journal_iso=_text(article_el, "./Journal/ISOAbbreviation"),
        year=_year(article_el),
        pub_date=_pub_date(article_el),
        publication_types=_publication_types(article_el),
        doi=_doi(node),
        authors=_authors(article_el),
        mesh_terms=_mesh_terms(citation),
        correction_reftypes=_correction_reftypes(citation),
    )


def _text(parent: ET.Element | None, path: str) -> str:
    if parent is None:
        return ""
    el = parent.find(path)
    if el is None:
        return ""
    return "".join(el.itertext()).strip()


def _abstract(article_el: ET.Element | None) -> str:
    if article_el is None:
        return ""
    parts = [
        "".join(at.itertext()).strip()
        for at in article_el.findall("./Abstract/AbstractText")
    ]
    return "\n\n".join(p for p in parts if p)


def _year(article_el: ET.Element | None) -> int | None:
    if article_el is None:
        return None
    pubdate = article_el.find("./Journal/JournalIssue/PubDate")
    if pubdate is None:
        return None
    year_text = pubdate.findtext("./Year")
    if not year_text:
        medline = pubdate.findtext("./MedlineDate") or ""
        match = _YEAR_RE.search(medline)
        year_text = match.group(0) if match else None
    try:
        return int(year_text) if year_text else None
    except ValueError:
        return None


def _publication_types(article_el: ET.Element | None) -> list[str]:
    if article_el is None:
        return []
    return [
        pt.text.strip()
        for pt in article_el.findall("./PublicationTypeList/PublicationType")
        if pt.text and pt.text.strip()
    ]


def _doi(node: ET.Element) -> str | None:
    # Authoritative: the article's own ID list. Fall back to ELocationID.
    for aid in node.findall("./PubmedData/ArticleIdList/ArticleId"):
        if aid.get("IdType") == "doi" and aid.text:
            return aid.text.strip()
    article_el = node.find("./MedlineCitation/Article")
    if article_el is not None:
        for el in article_el.findall("./ELocationID"):
            if el.get("EIdType") == "doi" and el.text:
                return el.text.strip()
    return None


def _authors(article_el: ET.Element | None) -> list[str]:
    if article_el is None:
        return []
    authors = []
    for a in article_el.findall("./AuthorList/Author"):
        last = a.findtext("./LastName")
        fore = a.findtext("./ForeName")
        if last and fore:
            authors.append(f"{fore} {last}")
        elif last:
            authors.append(last)
        else:
            collective = a.findtext("./CollectiveName")
            if collective:
                authors.append(collective.strip())
    return authors


def _mesh_terms(citation: ET.Element | None) -> list[str]:
    if citation is None:
        return []
    return [
        m.text.strip()
        for m in citation.findall("./MeshHeadingList/MeshHeading/DescriptorName")
        if m.text and m.text.strip()
    ]


def _correction_reftypes(citation: ET.Element | None) -> list[str]:
    if citation is None:
        return []
    reftypes = []
    for c in citation.findall(
        "./CommentsCorrectionsList/CommentsCorrections"
    ):
        rt = c.get("RefType")
        if rt:
            reftypes.append(rt)
    return reftypes
