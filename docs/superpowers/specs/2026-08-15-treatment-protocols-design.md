# Treatment Methods & Exercises panel — design

**Date:** 2026-08-15
**Status:** Implemented and verified live. §9 records what the live runs
changed about this design — read it before trusting the sections above.
**Feature:** When the user searches a pathology, the app additionally shows the
evidence-based *treatment methods and exercises* for that pathology, each with
reference links and, where a real source figure exists, a step-by-step visual.

---

## 1. Product rule this feature must not break

> When the system cannot establish that content meets the configured evidence
> and source-quality requirements, it must omit the content rather than lower
> the evidence standard. — PRD, Product Principle

Everything below is subordinate to that. A missing treatment row, a missing
dosage, or a missing figure is always preferable to an invented one.

## 2. What the user sees

Above the existing result list in Clinical Search, a **Treatment methods**
panel. One card per treatment method, ordered by strength of supporting
evidence:

```
▼  ECCENTRIC LOADING
   Supported by 5 studies:  2 systematic reviews · 3 RCTs
   ───────────────────────────────────────────────
   Dosage as reported in each source:
   • 3×15, twice daily, 12 weeks      SR  2025  ↗
   • 3 sets, 3×/week, 8 weeks         RCT 2024  ↗
   • Not reported in source           RCT 2023  ↗
   ───────────────────────────────────────────────
   [figure]  Caption verbatim from PMC4981065.
             "Step 1: Perform heel raise… step 2: …"
             PMC · CC BY 4.0 · View source figure ↗
```

Every dosage row is bound to exactly **one** study. Rows are never merged,
averaged, or generalized across studies.

## 3. Pipeline

```
search query (existing run_search, cached)
   ↓  top K=10 eligible studies, interventional designs first
extractor.py   — one Gemini call per study, grounded in that study's
                 abstract only; structured output; temperature 0
   ↓
grounding.py   — DETERMINISTIC verification, no LLM:
                 · evidence_span must be a normalized substring of the
                   abstract  → else the whole record is REJECTED
                 · every digit-number in dosage/duration/effect must
                   occur in the abstract (with number-word expansion)
                   → else that field becomes "Not reported…" and the
                     drop is recorded in dropped_fields
   ↓
cluster.py     — normalize intervention names, merge by curated synonym
                 map then token-set similarity ≥ 0.6
   ↓
figures.py     — Open-i (NLM) → PMC figure candidates, scored & filtered
   ↓
/api/protocol  → UI panel
```

### 3.1 Why per-study extraction, not cross-study synthesis

A single call over 10 abstracts can attribute a finding from study 3 to
study 5, and that error is invisible downstream. One abstract per call keeps
the existing guarantee already relied on by `summarizer.py`: the model
physically cannot see any text but the one source it is describing.

### 3.2 The grounding verifier is the core of "no invention"

`summarizer.py` today *instructs* the model not to invent. This feature
*checks*. `grounding.verify_record` is pure Python, fully unit-testable, and
runs after every extraction:

- **`evidence_span`** — the model must quote the abstract. Normalized
  (casefold, punctuation and whitespace collapsed) substring check. Failure
  rejects the record entirely; a model that cannot quote its source does not
  get to make a claim.
- **numbers** — `{3, 15, 12}` extracted from "3×15, twice daily, 12 weeks"
  must all appear in the abstract's number set. The abstract's set is
  expanded with number-words (`three` → `3`) so a legitimate reformatting is
  not punished. Any unmatched number blanks the field.
- Fields blanked this way become the existing PRD string
  `"Not reported in available source information."` and are listed in
  `dropped_fields` so the behaviour is auditable, not silent.

### 3.3 Figures — measured constraints, not assumptions

Probed live on 2026-08-15:

| Finding | Consequence for the design |
|---|---|
| Open-i returns `pmid` alongside `pmcid` | Result-set matching needs no extra `elink` call |
| `image.caption` carries `<b>` search-highlight tags | Tags stripped; the remaining text is used **verbatim**, never edited |
| Open-i has **no** license field; `oa.fcgi` says `license="none"` for some PMC figures | The license is fetched per PMCID from the PMC OA service and shown **only when actually declared**. Never claim a license we did not verify |
| ~60–80% of sampled rehab figures are CC-licensed | A declared open license is a ranking bonus, not a hard gate |
| Step-marked captions are rare (~13% of a naive sample) | Fetch 30 candidates and rank for step markers rather than taking the top hit |
| Open-i rate-limits rapid sequential calls (timeouts, RemoteDisconnected) | Throttle + bounded retry; failure degrades to "no figure", never to an error |

**Scoring** (highest wins; below threshold → no figure shown):

| Signal | Score |
|---|---|
| `pmid` is one of the studies shown in this panel | +100 |
| Caption has step/panel markers (`Step 1`, `(A)`, `Position 2`, `Phase 3`) | +50 |
| Caption has exercise vocabulary (exercise, protocol, position, technique, training, stretch, posture) | +20 |
| PMC OA declares an open license | +10 |
| Caption is a results/methods artefact (forest plot, CONSORT, flow chart, boxplot, histogram, Kaplan-Meier, micrograph, radiograph, MRI scan) | **−1000** |

A forest plot displayed under the heading "step-by-step" would be a worse
failure than showing nothing, hence the veto weight.

## 4. Modules

| File | Responsibility | Depends on |
|---|---|---|
| `app/protocols/models.py` | `InterventionRecord`, `TreatmentMethod`, `Figure` dataclasses | — |
| `app/protocols/grounding.py` | Deterministic verification. **No LLM, no network.** | models |
| `app/protocols/extractor.py` | One grounded Gemini extraction per study; cache | models, grounding, store |
| `app/protocols/cluster.py` | Intervention-name normalization and merging | models |
| `app/protocols/figures.py` | Open-i client, caption scoring, PMC license lookup | models |
| `app/protocols/service.py` | Orchestration: studies → panel payload | all of the above |

`app/summarizer.py` is not modified. The existing pipeline, validator and
PubMed client are not modified.

## 5. Storage

Two cache tables added to `store.py`, mirroring the existing `summaries`
shape:

```sql
CREATE TABLE protocols (pmid TEXT PRIMARY KEY, cache_key TEXT NOT NULL,
                        model TEXT NOT NULL, data TEXT NOT NULL,
                        created_at TEXT NOT NULL);
CREATE TABLE figures  (cache_key TEXT PRIMARY KEY, data TEXT NOT NULL,
                       created_at TEXT NOT NULL);
```

`protocols` is purged alongside `summaries` in `remove_articles`, so a study
that Rule F later disqualifies cannot survive in the treatment panel.

## 6. API

`GET /api/protocol?q=<pathology>` →

```jsonc
{
  "query": "achilles tendinopathy",
  "status": "ok",              // ok | no_api_key | rate_limited | no_evidence
  "studies_considered": 10,
  "methods": [{
    "name": "Eccentric loading",
    "study_count": 5,
    "evidence_mix": {"Systematic Review / Meta-analysis": 2, "Randomized Controlled Trial": 3},
    "top_rank": 1,
    "rows": [{
      "pmid": "…", "title": "…", "evidence_class": "…", "year": 2025,
      "url": "https://pubmed.ncbi.nlm.nih.gov/…/",
      "dosage": "3 sets × 15 repetitions, twice daily",
      "duration": "12 weeks",
      "reported_effect": "…",
      "evidence_span": "…verbatim quote from the abstract…",
      "dropped_fields": []
    }],
    "figure": {
      "pmcid": "4981065", "image_url": "https://openi.nlm.nih.gov/imgs/512/…",
      "caption": "…verbatim…", "license": "CC BY 4.0" /* or null */,
      "article_url": "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC4981065",
      "from_result_set": true, "has_steps": true
    }
  }]
}
```

Failure handling follows the existing conventions: PubMed failure → 502 with
no substituted content; Gemini unavailable → `no_api_key`, panel hidden, the
validated result list unaffected; Open-i failure → `figure: null`.

## 7. Testing

Unit (no network, no LLM):

- `grounding` — invented number blanks the field; legitimate number survives;
  number-word expansion; non-quoting `evidence_span` rejects the record;
  `dropped_fields` is populated.
- `cluster` — synonym merge, case/punctuation normalization, near-miss
  similarity merge, distinct interventions stay distinct.
- `figures` — caption tag stripping preserves text verbatim; forest-plot veto;
  step-marker detection; result-set PMID preference; threshold produces no
  figure rather than a bad one.
- `extractor` — fake client, as `test_summarizer.py` does; verifies the model
  never sees more than one abstract, and that a hallucinated dosage is
  stripped before it leaves the extractor.
- `api` — endpoint shape, statuses, and that a Gemini outage never 500s.

Live end-to-end against real PubMed + Open-i + Gemini before sign-off.

## 8. Explicitly out of scope

- Feed view (the request is about entering a pathology → Clinical Search).
- Generating, drawing, or compositing any image.
- Any non-academic image source (decided: PMC Open Access only).
- Cross-study effect pooling or any statement stronger than what one
  abstract states.
