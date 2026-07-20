# Build Status

## 2026-07-20 — P0 review-fix round

Closed the three P0 gaps from the prior code review. Scope was deliberately limited to P0 only (no P1/P2 work): the UI, the PubMed retrieval pipeline, and the validator's hard-gate philosophy were all left untouched — only ranking and classification logic (additive, non-eligibility-affecting) and a new periodic re-validation step were added.

### 1. Clinical relevance measurement (PRD §1.3 / §3.1 / §2.3)

Previously, ranking was evidence-hierarchy-only — there was no clinical-relevance signal at all; within the same evidence class, order was whatever PubMed happened to return. Added `app/evidence/relevance.py`: deterministic, rule-based term-overlap scoring against metadata the record already carries (title/abstract/MeSH) — `topic_relevance_score`, `rehab_relevance_score`, `query_relevance_score`, and the composite `clinical_relevance`. No LLM, no new network calls; it only orders already-eligible records, never affects eligibility.

Wired into both places ranking actually happens for the user:
- `pipeline._rank` (used by `run_search`) — now sorts by query/clinical relevance, then evidence hierarchy, then recency, then rehab relevance, matching the PRD's explicit §2.3 ranking order.
- `Store.get_feed` (used by `/api/feed`) — same four-factor order, matching §3.1. This was a separate code path from `pipeline._rank` and needed its own fix; `refresh_feed` never ranks at ingestion time, only `get_feed` does at read time.

### 2. Evidence classification (PRD Rule G)

Cohort/observational designs are usually signalled by PubMed via MeSH descriptors (e.g. "Prospective Studies", "Cohort Studies", "Retrospective Studies"), not Publication Type — the old classifier only read Publication Type, so most real cohort studies fell into the generic "Other Study" bucket. `classify_evidence` now also reads `mesh_terms`. Also broadened the RCT tier to include "Pragmatic Clinical Trial" and the Controlled Clinical Trial tier to include phase-qualified/adaptive/equivalence trial publication types, which were previously unrecognized.

Deliberately did **not** invent new evidence-class labels (e.g. a separate "Case-Control Study" tier): `static/app.js` hardcodes the same 6 label strings for the evidence-hierarchy pyramid rail and the study-type filter dropdown, so a new label would render with a wrong/default pyramid level and never be selectable in the filter — a UI change in effect even without touching UI files. Case-control and cross-sectional studies still classify as "Other Study" (an honest label, not a bug) rather than being mislabeled as "Cohort Study".

Priority order is preserved: publication-type signals (SR/CPG/RCT/CCT) are still checked before the MeSH-based cohort check, so e.g. an RCT that also carries a "Prospective Studies" MeSH term still classifies as RCT, not Cohort Study.

Existing cached records keep whatever `evidence_class` they were originally stored with — reclassification only happens on next ingestion or re-validation of that record, consistent with the store's existing "cache never re-decides anything at read time" principle.

### 3. Periodic re-validation for retractions/corrections (PRD Rule F)

Added `pipeline.revalidate_cached_articles`: on each call, re-`efetch`s a bounded batch (default 25) of the longest-unchecked cached PMIDs (tracked via the existing `articles.fetched_at` column — no schema migration needed) and re-runs them through the same `validate()` gate used at ingestion. Records no longer eligible (e.g. now-retracted) are purged from `articles`/`feed_items`/`summaries`; a PubMed fetch failure leaves the cache untouched rather than dropping anything. Default re-check interval is 7 days (not mandated by the PRD; chosen to balance staleness risk against NCBI load for a single-user app).

Wired into the existing `/api/refresh` endpoint — which `static/app.js` already auto-calls whenever the loaded feed is stale (>24h) — rather than standing up a new scheduler/daemon process. This makes re-validation genuinely periodic in practice without adding new infrastructure or touching the UI. The response gains a `revalidation: {checked, removed}` field as a sibling of the existing `new` field; `new` itself is untouched (still category-slug → int only), since the frontend sums its values for the "N new studies added" toast and merging revalidation counts into it would have silently corrupted that number.

### Tests

129 tests passing (up from the 99-test baseline; 30 new tests added across `tests/test_relevance.py` (new file), `tests/test_pipeline.py`, `tests/test_store.py`, `tests/test_validator.py`, `tests/test_api.py`). All pre-existing tests pass unmodified except where ranking behavior intentionally changed (and those were extended, not weakened). Verified against the real `data/pt_evidence.db` (79 cached feed items): opens and serves correctly with the updated code, no migration required.

### Explicitly out of scope this round

P1/P2 items untouched: MeSH/synonym query expansion beyond what relevance scoring needed, PEDro/Cochrane integration, bookmarks, personalized alerts, PDF upload, evidence comparison, multi-user features.
