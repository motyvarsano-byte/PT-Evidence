# PT Evidence — Private Clinical Research Intelligence (MVP)

A private, single-user web app that discovers, validates, and summarizes recent
evidence-based research for **orthopedic** and **pelvic floor** physical therapy.
Every displayed study comes from PubMed/MEDLINE, passes hard source-validation
gates, and links to the original publication. AI clinical summaries are grounded
**only** in the retrieved source abstract — never invented.

## Run it

```
pip install -r requirements.txt
python run.py
```

Then open **http://127.0.0.1:8017**

The first feed load fetches live from PubMed and can take up to a minute; after
that, results are cached in `data/pt_evidence.db`.

## What works

- **Research Feed** — Orthopedics & Pelvic Floor categories, filterable by study
  type and publication window (7/30/90 days). Ranked by evidence hierarchy, then
  recency. Refreshes on demand from PubMed.
- **Clinical Search** — natural-language pathology/intervention search, restricted
  at the source to the **last 5 years**, deduplicated, validated, and ranked.
- **Study-type / evidence labels** — Systematic Review / Meta-analysis, Clinical
  Practice Guideline, RCT, Controlled Clinical Trial, Cohort Study, Other.
- **Article detail** — full citation, provenance (PMID/DOI), verbatim source
  abstract, and a structured AI clinical summary.
- **Hard validation gates (PRD §3.3)** — approved source only, provenance, excluded
  publication types (editorials/letters/etc.), retraction filtering, 5-year window,
  deduplication. General web content can never enter the pipeline.
- **Failure-safe states** — a PubMed outage returns an explicit error and never
  substitutes web content; a missing AI key or abstract degrades gracefully while
  still showing the validated record.

## Enabling AI summaries — the one thing that needs a key

The app runs fully without an API key; AI summaries show a "key missing" notice.
To turn them on, create a file named **`.env`** in this folder
(`Projects/pt-evidence/.env`) containing:

```
GEMINI_API_KEY=...your key...
```

Get a key at https://aistudio.google.com/apikey (Google AI Studio → Get API key).
Then restart `python run.py`. Summaries are generated with `gemini-3.5-flash-lite`
(override via `PT_EVIDENCE_MODEL`), cached per article, and re-grounded only if
the source abstract changes. The model is called with no tools attached, so it
can only summarize the validated abstract text it's given — it cannot browse,
search, or produce its own citations.

## Tests

```
python -m pytest tests/ -q          # offline unit/integration tests (deterministic)
python -m app.evidence.live_e2e     # live retrieval + validation check against real PubMed
```

## Architecture

```
PubMed E-utilities ──► parser ──► dedup ──► validator (hard gates) ──► SQLite cache
                                                                          │
                              ┌───────────────────────────────────────────┤
                              ▼                                           ▼
                       FastAPI JSON API                          AI summarizer
                       (feed / search / article)         (grounded, cached, key-gated)
                              │
                              ▼
                    static/  single-page UI
```

- `app/evidence/` — PubMed client, XML parser, validator, models (the approved
  retrieval + validation core).
- `app/store.py` — SQLite cache (articles, feed membership, summaries, search cache).
- `app/pipeline.py` — search + feed orchestration (retrieve → validate → rank → store).
- `app/summarizer.py` — grounded AI summaries with hallucination controls.
- `app/main.py` — FastAPI endpoints + UI shell.
- `static/` — the single-page clinical UI.
- `run.py` — local entry point (loads `.env`, wires everything, serves on :8017).

Not a clinical decision support system. Always verify the original publication
before clinical application.
