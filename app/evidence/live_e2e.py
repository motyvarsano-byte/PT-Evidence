"""Live end-to-end verification of the retrieval + validation spike.

Runs representative Orthopedics and Pelvic Floor clinical queries against the
REAL PubMed E-utilities API, pushes every record through the same pipeline the
product will use (retrieve -> parse -> dedup -> validate -> rank), and reports
against the PRD KPIs.

Run:  python -m app.evidence.live_e2e
"""
from __future__ import annotations

import os
import sys
import time
from collections import Counter
from datetime import date

from .pubmed_client import PubMedClient
from .validator import validate_batch

CONTACT_EMAIL = os.environ.get("PT_EVIDENCE_CONTACT_EMAIL", "contact@example.invalid")

QUERIES = {
    "Orthopedics": [
        "Achilles tendinopathy rehabilitation",
        "anterior cruciate ligament reconstruction return to sport",
        "exercise therapy for knee osteoarthritis",
    ],
    "Pelvic Floor": [
        "pelvic floor muscle training for urinary incontinence",
        "postpartum pelvic floor rehabilitation",
        "pelvic floor training after prostatectomy",
    ],
}

RETMAX = 25
COURTESY_DELAY = 0.4  # stay under NCBI's 3 requests/sec without an API key


def run_query(client: PubMedClient, query: str, now: date) -> dict:
    pmids = client.esearch(query, now=now, retmax=RETMAX)
    time.sleep(COURTESY_DELAY)
    articles = client.efetch(pmids) if pmids else []
    time.sleep(COURTESY_DELAY)

    results = validate_batch(articles, now=now)
    eligible = [a for a, r in results if r.eligible]
    class_by_pmid = {a.pmid: r for a, r in results}

    reason_counts: Counter[str] = Counter()
    for _, r in results:
        for reason in r.reasons:
            reason_counts[reason] += 1

    ranked = sorted(
        eligible,
        key=lambda a: (class_by_pmid[a.pmid].evidence_rank, -(a.year or 0)),
    )
    return {
        "query": query,
        "retrieved": len(articles),
        "unique": len(results),
        "eligible": eligible,
        "ranked": ranked,
        "class_by_pmid": class_by_pmid,
        "reason_counts": reason_counts,
    }


def run_negative_control(client: PubMedClient, now: date) -> dict:
    """Deliberately retrieve excluded/retracted content from REAL PubMed and
    confirm the validator filters all of it out (proves the gate fires on live
    data, not just on the offline fixture)."""
    term = (
        "physiotherapy AND (Editorial[ptyp] OR Letter[ptyp] OR Comment[ptyp] "
        "OR Retracted Publication[ptyp])"
    )
    pmids = client.esearch(term, now=now, retmax=30, pt_relevance=False)
    time.sleep(COURTESY_DELAY)
    articles = client.efetch(pmids) if pmids else []
    time.sleep(COURTESY_DELAY)

    results = validate_batch(articles, now=now)
    eligible = [a for a, r in results if r.eligible]
    reason_counts: Counter[str] = Counter()
    for _, r in results:
        for reason in r.reasons:
            reason_counts[reason] += 1
    return {
        "retrieved": len(articles),
        "eligible": eligible,
        "reason_counts": reason_counts,
    }


def _provenance_ok(article) -> bool:
    return bool(
        article.source == "PubMed"
        and article.pmid
        and article.title
        and article.year
        and article.url
    )


def main() -> int:
    now = date.today()
    window_start = date(now.year - 5, now.month, now.day)
    client = PubMedClient(email=CONTACT_EMAIL)

    print("=" * 72)
    print("PT-EVIDENCE — LIVE RETRIEVAL + VALIDATION SPIKE")
    print(f"Run date: {now}   Evidence window: {window_start} .. {now} (last 5 yrs)")
    print("Source allowlist: PubMed/MEDLINE only")
    print("=" * 72)

    all_eligible = []
    total_retrieved = total_unique = 0
    agg_reasons: Counter[str] = Counter()
    agg_classes: Counter[str] = Counter()

    for category, queries in QUERIES.items():
        print(f"\n############ CATEGORY: {category} ############")
        for query in queries:
            stats = run_query(client, query, now)
            total_retrieved += stats["retrieved"]
            total_unique += stats["unique"]
            agg_reasons.update(stats["reason_counts"])
            all_eligible.extend(stats["eligible"])

            print(f"\n>> QUERY: {query}")
            print(
                f"   retrieved={stats['retrieved']}  unique={stats['unique']}  "
                f"eligible={len(stats['eligible'])}"
            )
            if stats["reason_counts"]:
                rej = ", ".join(
                    f"{k}={v}" for k, v in sorted(stats["reason_counts"].items())
                )
                print(f"   rejected: {rej}")
            for a in stats["ranked"][:3]:
                ev = stats["class_by_pmid"][a.pmid].evidence_class
                agg_classes[ev] += 1
                print(f"     - [{ev}] {a.year}  PMID {a.pmid}")
                print(f"       {a.title[:88]}")
                print(f"       {a.url}  DOI={a.doi or 'n/a'}")

    # ---- Negative control: junk from real PubMed must be filtered ---------
    print("\n############ NEGATIVE CONTROL (excluded/retracted) ############")
    neg = run_negative_control(client, now)
    neg_rejected = neg["retrieved"] - len(neg["eligible"])
    print(f"   retrieved (editorials/letters/comments/retractions) = {neg['retrieved']}")
    print(f"   filtered out = {neg_rejected}   leaked through = {len(neg['eligible'])}")
    print(f"   rejection reasons: {dict(sorted(neg['reason_counts'].items()))}")

    # ---- KPI verdict ------------------------------------------------------
    non_pubmed = [a for a in all_eligible if a.source != "PubMed"]
    bad_provenance = [a for a in all_eligible if not _provenance_ok(a)]
    out_of_window = [a for a in all_eligible if a.year and a.year < window_start.year]

    print("\n" + "=" * 72)
    print("AGGREGATE")
    print("=" * 72)
    print(f"Total retrieved (raw records)........ {total_retrieved}")
    print(f"Total unique (after dedup)........... {total_unique}")
    print(f"Total eligible (passed all gates).... {len(all_eligible)}")
    print(f"Rejections by rule: {dict(sorted(agg_reasons.items()))}")
    print(f"Eligible evidence mix (top-3 shown): {dict(agg_classes)}")

    print("\nKPI CHECKS")
    print(f"  [{'PASS' if not non_pubmed else 'FAIL'}] "
          f"Zero non-academic sources (0% non-PubMed): {len(non_pubmed)} violations")
    print(f"  [{'PASS' if not bad_provenance else 'FAIL'}] "
          f"100% provenance (PMID+title+year+URL): {len(bad_provenance)} violations")
    print(f"  [{'PASS' if not out_of_window else 'FAIL'}] "
          f"5-year window enforced: {len(out_of_window)} out-of-window leaks")
    junk_filtered = neg["retrieved"] > 0 and len(neg["eligible"]) == 0
    print(f"  [{'PASS' if junk_filtered else 'FAIL'}] "
          f"Negative control: {neg_rejected}/{neg['retrieved']} junk records filtered, "
          f"{len(neg['eligible'])} leaked")

    ok = (
        not (non_pubmed or bad_provenance or out_of_window)
        and len(all_eligible) > 0
        and junk_filtered
    )
    print("\nRESULT:", "SPIKE PASSED" if ok else "SPIKE FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
