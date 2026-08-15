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
   ↓  select_studies: 12 eligible studies, 6 slots reserved for trials (§9)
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
/api/protocol  → UI panel   (~5s)

then, per method, on its own request:
figures.py     — Open-i (NLM) → PMC figure candidates, scored & filtered
   ↓
/api/protocol/figure → the card fills in, or stays without a picture
```

Figures sit behind a second request because Open-i is the least reliable
dependency in the app; see §9.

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

**Hard gates first** — a candidate failing any of these is discarded outright,
never ranked. A forest plot displayed under the heading "step-by-step" would
be a worse failure than showing nothing:

| Gate | Rejects |
|---|---|
| Usable image and non-empty caption | items Open-i returns without a render |
| Caption is not a results/methods artefact | forest plot, CONSORT, PRISMA, boxplot, Kaplan-Meier, micrograph, radiograph, MRI — **and** statistical vocabulary: mean difference, confidence interval, odds ratio, pooled, heterogeneity, SUCRA (§9) |
| Caption or article title names this treatment | figures of a *different* treatment; the pathology deliberately does not count (§9) |
| Caption has step markers or treatment vocabulary | figures that are about the topic but show no treatment |
| Not already used by a higher-ranked method | the same picture under two headings |

**Ranking**, among candidates that survive every gate:

| Signal | Score |
|---|---|
| `pmid` is one of the studies shown in this panel | +100 |
| Caption has step/panel markers (`Step 1`, `(A)`, `Position 2`, `Phase 3`) | +50 |
| Caption has treatment vocabulary | +20 |
| PMC OA declares an open license (checked for the top 2 only) | +10 |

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
  "status": "ok",              // ok | no_treatments | no_api_key | rate_limited | error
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
    "figure": null            // always null here; see the figure endpoint
  }],
  "figure_methods": ["Eccentric loading", "…"]   // which to request figures for
}
```

`GET /api/protocol/figure?q=<pathology>&method=<name>` →

```jsonc
{
  "figure": {
    "pmcid": "4981065", "image_url": "https://openi.nlm.nih.gov/imgs/512/…",
    "caption": "…verbatim, tags stripped, otherwise unedited…",
    "license": "CC BY 4.0" /* or null when PMC declares none */,
    "article_url": "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC4981065",
    "from_result_set": false, "has_steps": true
  }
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

## 9. What the live runs changed

Everything below was found by running the feature against the real PubMed,
Gemini and Open-i services, not by reasoning about it. Each has a regression
test named after the failure.

**Study selection — reviews state conclusions, not protocols.** The first
live panel for "achilles tendinopathy" drew ten systematic reviews and
returned *every single dosage as "not reported"*. Ranking by evidence
hierarchy was selecting exactly the studies least likely to describe a
protocol. `select_studies` now reserves 6 of 12 slots for trials. Twelve is
the ceiling: the free Gemini tier allows 15 requests per minute.

**A picture of the wrong treatment.** Open-i's text search answered
"corticosteroid injection achilles tendinopathy" with a bridging-exercise
photograph, and the panel showed it under the injection heading. Figures now
have to name the treatment: `topic_terms` builds match terms from the wording
the studies themselves used, and deliberately excludes the pathology —
allowing "achilles" to satisfy the gate had put that same photograph under
"Education / advice". Being about the right body part is not being about the
right treatment. A method with no specific wording (the "protocol not
specified" bucket) gets no figure at all, and no figure is reused twice in
one panel.

**A forest plot that never says "forest plot".** Caught only by looking at
the rendered page: "Standardised mean differences for outcomes of pain &
function following intervention with exercise modalities" passed every veto
term and was displayed as an illustration of eccentric loading. The veto list
now covers statistical vocabulary — mean difference, confidence interval,
odds ratio, pooled, heterogeneity, SUCRA — because a caption that reports
statistics is a results figure whatever it is named.

**323s → 4.9s, by taking figures off the critical path.** Timings: extraction
of 12 studies runs in **5.6s**; a single Open-i lookup was measured at
**79.8s before failing**, and four of those ran the panel out to 323s — for
pictures, while the evidence had been ready in five seconds. Figures moved to
`GET /api/protocol/figure`, requested per method by the client after the
evidence is on screen. `_methods_for` rebuilds the methods from the protocol
cache, so that second request costs no model calls.

**Two bugs the concurrency exposed.**
- `gemini-3.5-flash-lite` rejects `thinking_budget` with 400. Reading the
  shared flag *after* the call meant that when four workers hit the rejection
  together, the first flipped the flag and the rest concluded they had never
  sent it — turning a recoverable rejection into a permanent error for those
  studies. Each attempt now records what it actually sent.
- The SDK sets no request timeout. One call hung for 81.8s. Now 25s.

**Never cache an outage as an absence.** Open-i rate-limits in bursts; three
separate windows during development returned nothing but read timeouts.
Caching those as "no qualifying figure exists" would have hidden real
illustrations for a month. `FigureLookupError` separates "the service did not
answer" from "the service answered and nothing qualified"; only the second is
cached.

### Known limits, accepted

- **Open-i is unreliable.** Verified working (it selects PMC4981065's
  three-panel eccentric heel-drop figure, score 70, over a forest plot), and
  verified degrading correctly when it is not. Successful lookups are cached
  for a month, so figures accumulate with use.
- **Eccentric loading does not appear for the broad query "achilles
  tendinopathy".** Its studies classify as "Other Study" (L6) and rank 13–19,
  below the 12-study cut — the app's documented MeSH-lag behaviour, not this
  feature's. The focused query "achilles tendinopathy eccentric exercise"
  returns it backed by 8 studies with a full dose. Fixing this would mean
  changing the evidence ranking, which is out of bounds.
- **A number can be quoted from the right sentence in the wrong role.** The
  verifier narrows this by requiring the number to sit in the quoted span,
  but cannot close it. Every row links to its source.
