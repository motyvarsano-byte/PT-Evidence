# Retrieval + Validation Spike

Proves one thing only: **we can reliably retrieve real research from PubMed and
apply the PRD's hard-gate validation rules to it.** No UI, no AI summaries.

## What's here

| File | Role |
|------|------|
| `models.py` | `Article` record; builds source URL programmatically (never via LLM). |
| `parser.py` | Parses PubMed efetch XML → `Article` list. |
| `validator.py` | Hard-gate rules (PRD §3.3): approved source, provenance, excluded types, retractions, 5-year window, dedup, evidence classification. |
| `pubmed_client.py` | NCBI E-utilities client: `esearch` (query→PMIDs, 5-yr window at source) + `efetch` (PMIDs→Articles). |
| `live_e2e.py` | Runnable live check against real PubMed with KPI verdict. |

## Run the offline tests (fast, deterministic)

```
pip install -r requirements.txt
python -m pytest tests/ -q
```

36 tests. The parser is pinned to a real captured efetch response
(`tests/fixtures/efetch_sample.xml`) with one of each record type
(Systematic Review, RCT, Editorial, Retracted, Letter).

## Run the live end-to-end check (hits real PubMed)

```
python -m app.evidence.live_e2e
```

Runs 6 clinical queries (3 Orthopedics + 3 Pelvic Floor), plus a negative
control that deliberately pulls editorials/letters/retractions and confirms
they are all filtered out. Prints a KPI verdict at the end.
