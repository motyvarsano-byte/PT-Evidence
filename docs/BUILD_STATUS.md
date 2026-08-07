# Build Status

## 2026-08-07 — pre-use interface sweep

Full functional and interface pass over the running app before daily use.
Backend untouched; three frontend fixes.

### Swept clean

189 cards render in 0.5s (8,049 nodes, DOMContentLoaded 206ms) — no
virtualization needed at this size. Zero console errors and zero failed
requests across feed, filters, search, modal, and keyboard flows. No horizontal
overflow at 1440/768/390px. Category, date and study-type filters all return
correct counts. The modal is a real modal: focus moves in, Tab is trapped,
Escape closes, focus returns to the invoking card, body scroll locks and
`overscroll-behavior: contain` prevents scroll chaining. Search enforces the
five-year window and shows the PRD's exact wording when nothing qualifies.
Dark mode is fully tokenized, and native `<select>` carries explicit
`background-color`/`color` so it stays readable in Windows dark mode. CSS
honors `prefers-reduced-motion`, uses no `transition: all`, and the single
`outline: none` has a visible focus replacement.

All 177 feed studies with an abstract now have a cached AI takeaway
(177/177 generated, zero failures). The two without one are exactly the two
records PubMed carries no abstract for — correct per PRD §4.4.

### Fixed

1. **Back button left the app.** Opening a study pushed no history entry, so
   the browser's Back — the reflex for "return to the results", especially on a
   phone — exited the app entirely. An open study is now a history entry
   (`#study/<pmid>`): Back closes the panel and returns to the feed. Closing via
   the X or Escape rewinds that entry so the two paths cannot desync (verified
   over repeated open/close cycles). Studies are now also deep-linkable —
   a cold load of `#study/<pmid>` opens that study with the feed underneath, and
   a hash pasted into an already-open tab opens it via `hashchange` (a
   same-document navigation never reloads, so the boot check alone missed it).

2. **Invisible separators.** `.dot-sep` and `.card-meta .sep` colored their `·`
   glyph with `--line-strong`, a *border* token, which vanishes against the
   surface — the search subheading read as words with gaps. Both now use
   `--faint`.

3. **Brand link `href="#"`** appended a bare `#` to the URL; now `href="/"`.

### Known, not bugs

- **82% of feed studies classify as "Other Study"** (155/189). These are all
  2026 publications and 137 of them carry no MeSH terms yet — PubMed indexing
  lags months behind publication, so the metadata to support a stronger label
  genuinely does not exist. PRD Rule G requires exactly this conservative
  behavior over guessing. Expect the mix to improve as records get indexed.
- **Search results show no AI takeaway until opened.** Search reaches studies
  outside the feed, which have no cached summary; the card shows "Summary not
  generated yet" and opening one generates it in ~2s. Pre-generating 30 results
  per search would cost ~2 minutes against the 15/minute quota.

## 2026-08-07 — first real-use round: AI summaries actually work

The app had never been exercised against a live Gemini key end-to-end. On first
real use, AI summaries failed for a large share of studies. Three distinct
causes, all in `app/summarizer.py`; retrieval, validation and the UI were not
touched. 129 → 137 tests.

### 1. Thinking tokens were eating the output budget

`gemini-3.5-flash` is a thinking model, and reasoning tokens are billed against
`max_output_tokens`. On a long abstract the model spent ~3,930 of the 4,096
budget thinking, leaving ~150 tokens for the answer — the JSON came back cut off
mid-string with `finish_reason=MAX_TOKENS`, which the finish-reason gate
correctly refused to render. The effect was backwards from what you'd want: the
longest, most informative studies were exactly the ones with no summary.

Fix: `thinking_config=ThinkingConfig(thinking_budget=0)`. Extracting stated
fields from supplied source text at temperature 0 needs no reasoning, so the
whole budget funds the answer. Observed answers are ~600–800 tokens, well
inside 4,096.

Some models (the lite tier) reject an explicit thinking budget with
`400 INVALID_ARGUMENT`. That is detected on the first rejection, the setting is
dropped, and the choice is remembered on the instance — one article pays for the
discovery, not every article.

### 2. No retry on transient provider errors

Gemini returns `503 UNAVAILABLE` ("high demand") sporadically. A single-user app
that gives up on the first one shows "summary unavailable" for a study that
summarizes fine a second later. Added a bounded retry (two retries, 1.5s then
4.0s) covering transient HTTP statuses *and* non-STOP finish reasons — a
truncated response is not an exception, so it needed to be routed into the same
loop. Permanent failures (404 unknown model, a 400 that survives dropping the
thinking config) still fail on the first attempt rather than stalling the
request for the backoff.

### 3. Default model had an unusable free-tier quota

`gemini-3.5-flash` free tier is capped at **20 requests per day**
(`GenerateRequestsPerDayPerProjectPerModel-FreeTier`) — a single browsing
session exhausts it, and every subsequent study shows a failure. Default is now
`gemini-3.5-flash-lite`, whose limit is 15 requests **per minute**; it returns
the full schema with equal fidelity in ~1.8s. `PT_EVIDENCE_MODEL` still
overrides, and the name was aligned in `.env.example`, `render.yaml`, `run.py`,
`README.md` and `DEPLOYMENT.md`.

Quota exhaustion now returns a distinct `rate_limited` status instead of a
generic `error`, and `static/app.js` renders it as an actionable warning
("reopen this study in a minute") rather than "summarization failed". This is
the only frontend change in this round.

### Verification

- 137 tests passing (8 new in `tests/test_summarizer.py`).
- Live end-to-end against the real key: 10/10 consecutive articles summarized,
  ~1.8s each, zero failures. Before the round the same set produced 6 failures.
- Live PubMed refresh succeeded (78 new studies; feed now 189 items) and
  re-validation checked 25 cached records, removing none.
- Clinical search returns 30 ranked results for "pelvic floor muscle training for
  postpartum urinary incontinence" with the five-year window enforced
  (2021-08-08 … 2026-08-07).
- Feed and article-detail views screenshot-verified in headless Chrome: all ten
  PRD §3.4 summary sections render, unreported fields correctly read "Not
  reported in available source information", and the source abstract is shown
  verbatim beneath the AI block.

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
