# Product Requirements Document (PRD)

## Evidence-Based Physical Therapy Research Intelligence Platform — Private MVP

**Document Status:** MVP Specification
**Product Type:** Private, single-user web application
**Primary Domain:** Physical Therapy — Orthopedics & Pelvic Floor Rehabilitation
**Primary User:** Clinical Physical Therapist
**Core Principle:** Evidence-Based Medicine (EBM) only
**Priority:** Clinical source integrity > relevance > recency > convenience

---

# 1. EXECUTIVE SUMMARY & OBJECTIVES

## 1.1 Product Overview

The product is a private web application designed to help a Physical Therapist returning to clinical practice efficiently discover, search, understand, and stay current with recent evidence-based research relevant to:

* Orthopedic physical therapy
* Musculoskeletal rehabilitation
* Pelvic health and pelvic floor rehabilitation

The MVP addresses a core clinical knowledge problem: high-quality research is distributed across academic databases, difficult to monitor continuously, and time-consuming to translate into clinically useful insights.

The application will provide two primary discovery mechanisms:

1. **Research Feed:** An automatically refreshed feed of recent, relevant clinical research.
2. **Clinical Search:** Pathology/topic-based retrieval restricted to research published within the **last five years**.

For each eligible study, the system will display verified bibliographic/source information, a direct link to the original academic record or paper, and an AI-generated clinical summary grounded exclusively in the retrieved source material.

The system is an **evidence discovery and summarization tool**, not a clinical decision support system and not a replacement for reviewing the original publication.

## 1.2 Product Objectives

The MVP must:

* Reduce time required to discover clinically relevant new research.
* Surface high-quality academic evidence rather than general web content.
* Help the clinician rapidly understand study methodology, findings, limitations, and potential clinical relevance.
* Provide traceability from every AI-generated summary to its underlying source.
* Prevent non-academic web content from entering the evidence pipeline.
* Prioritize evidence quality and source integrity over retrieval volume.

## 1.3 Core KPIs

### Data Accuracy

**Target:** 100% of displayed records must be traceable to an approved academic source.

Every displayed study must contain sufficient source metadata to establish provenance, such as PMID, DOI, PEDro record, Cochrane identifier, or equivalent verified academic database identifier.

No AI-generated or manually fabricated citations may be presented as source records.

### Clinical Relevance

Search and feed results should demonstrate high relevance to:

* Physical therapy
* Rehabilitation
* Orthopedics/MSK
* Pelvic floor/pelvic health
* Exercise and conservative management
* Clinically relevant diagnosis, assessment, prognosis, or treatment

**MVP operational target:** ≥90% of the top 10 results for representative test queries should be judged clinically relevant by the target Physical Therapist.

### Zero-Tolerance Non-Academic Source Policy

**Target:** 0% unapproved web sources.

The application must not retrieve evidence content from:

* Blogs
* Forums
* Social media
* Influencer content
* Commercial clinic articles
* SEO medical websites
* General news
* Unsourced health portals
* AI-generated web pages
* Patient testimonials
* Personal opinions

Search must operate through an explicit **allowlist of approved academic data sources**, not general-purpose web search.

---

# 2. USER PERSONA & USER JOURNEY

## 2.1 Primary User Persona

### Clinical Physical Therapist Returning to Practice

The MVP serves one clinician with prior Physical Therapy training who is returning to active practice and needs to efficiently update clinical knowledge.

**Clinical focus:**

* Orthopedic rehabilitation
* Musculoskeletal conditions
* Pelvic floor rehabilitation
* Pelvic health

**Primary needs:**

* Understand what has changed in recent evidence.
* Identify recent high-quality studies.
* Search specific pathologies quickly.
* Understand research without initially reading every full paper.
* Distinguish clinically meaningful findings from low-quality information.
* Access original sources for deeper review.

**Constraints:**

* Limited time for literature surveillance.
* Variable familiarity with newer terminology and interventions.
* Research overload.
* Paywalls or incomplete full-text availability.
* Need for trustworthy synthesis without fabricated conclusions.

---

## 2.2 Research Feed User Journey

1. User opens the application.
2. Dashboard loads the latest validated research feed.
3. User selects or views a clinical category:

   * Orthopedics
   * Pelvic Floor
   * All
4. User optionally filters by:

   * Publication date
   * Study type
   * Clinical topic
   * Evidence priority
5. User scans article cards containing:

   * Title
   * Publication/year
   * Study type
   * Source database
   * Clinical topic
   * Short AI-generated takeaway
6. User opens a study.
7. System displays:

   * Citation/source information
   * Study objective
   * Study design
   * Population
   * Intervention/exposure
   * Comparator, if applicable
   * Outcomes
   * Key findings
   * Clinical relevance
   * Limitations/cautions
8. User selects **View Original Source** to inspect the source record or publication.

The interface must visually distinguish **source-derived facts** from **AI-generated synthesis**.

---

## 2.3 Clinical Search User Journey

1. User enters a pathology, condition, intervention, or clinical question.

Example:

> “Pelvic floor muscle training for postpartum urinary incontinence”

2. System parses the query into relevant clinical concepts and synonyms.
3. Search executes only against approved academic sources.
4. System applies a rolling publication window:

> Publication date ≥ current date minus 5 years.

5. Results are normalized and deduplicated.
6. Validation rules remove ineligible records.
7. Results are ranked by:

   * Query relevance
   * Evidence hierarchy
   * Recency
   * Rehabilitation/physical therapy relevance
8. User opens a result.
9. AI-generated summary is displayed alongside source metadata.
10. User can open the original source.

If no qualifying research is found, the system must explicitly state:

> “No qualifying evidence meeting the current source, date, and quality criteria was found.”

The application must never substitute lower-quality web content simply to produce results.

---

# 3. FUNCTIONAL REQUIREMENTS & DATA FILTERING

## 3.1 Feature 1 — Research Feed

### Purpose

Provide a continuously refreshed stream of recent research relevant to Orthopedics and Pelvic Floor Rehabilitation.

### Approved Source Strategy

**Primary MVP source:**

* PubMed/MEDLINE via NCBI E-utilities/API

**Additional high-value sources where technically/licensing feasible:**

* Cochrane Library
* PEDro

Other academic aggregators may support metadata enrichment but must not weaken the approved-source policy.

### Feed Categories

At minimum:

**Orthopedics**

Example concepts:

* Low back pain
* Neck pain
* Osteoarthritis
* Tendinopathy
* Sports injury
* ACL rehabilitation
* Shoulder disorders
* Rotator cuff disorders
* Post-operative rehabilitation
* Musculoskeletal pain
* Therapeutic exercise

**Pelvic Floor / Pelvic Health**

Example concepts:

* Urinary incontinence
* Pelvic organ prolapse
* Pelvic pain
* Dyspareunia
* Postpartum rehabilitation
* Pregnancy-related pelvic girdle pain
* Pelvic floor muscle training
* Male pelvic health
* Post-prostatectomy rehabilitation

Search vocabularies should combine controlled terminology such as MeSH with curated clinical synonyms.

### Update Frequency

Backend retrieval:

* Daily scheduled ingestion preferred.

UI:

* Display newly discovered studies since previous refresh.
* Support “Latest,” “Past 7 Days,” and “Past 30 Days” views where data volume permits.

### Feed Ranking

Ranking should consider:

1. Clinical relevance
2. Evidence hierarchy/study design
3. Publication recency
4. Rehabilitation relevance

Ranking must not imply that recency automatically equals higher evidence quality.

---

## 3.2 Feature 2 — Pathology/Clinical Search

### Search Input

Single prominent search field supporting natural clinical terminology.

Examples:

* “Achilles tendinopathy”
* “ACL return to sport”
* “Postpartum urinary incontinence”
* “Pelvic floor therapy after prostatectomy”
* “Exercise for knee osteoarthritis”

### Five-Year Date Rule

Clinical Search results must be restricted to publications within a **rolling five-year window from the date of search**.

Implementation requirement:

```text
publication_date >= current_date - 5 years
```

This rule must be applied at the data-source query level where possible and validated again after retrieval.

The UI should display:

> “Evidence window: Last 5 years”

### Query Parsing

The search pipeline should:

1. Normalize user input.
2. Identify pathology/condition.
3. Identify intervention where present.
4. Identify population/context where present.
5. Expand recognized synonyms.
6. Map appropriate terms to MeSH/controlled vocabulary where possible.
7. Add PT/rehabilitation relevance terms where appropriate.
8. Query only approved academic databases.

LLM-generated query expansion may be used only as a search aid. It must never invent source records.

### Example

Input:

> “Frozen shoulder exercise”

Potential expansion:

```text
("adhesive capsulitis" OR "frozen shoulder")
AND
("exercise therapy" OR rehabilitation OR "physical therapy")
```

---

## 3.3 Data Validation Rules

This is a **hard-gate system requirement**.

A record may be displayed only if it passes source validation.

### Rule A — Approved Source

The record must originate from an approved academic source connector.

For MVP:

* PubMed/MEDLINE

Where integrations are available and legally/technically permitted:

* PEDro
* Cochrane Library

General web search must not feed the clinical evidence pipeline.

### Rule B — Provenance

Every displayed study must have:

* Verified source identifier, AND
* Title, AND
* Publication information sufficient for citation, AND
* Direct source URL or DOI where available.

Records failing provenance checks must not be displayed.

### Rule C — Publication Type

The system should prioritize:

* Systematic reviews
* Meta-analyses
* Randomized controlled trials
* Clinical practice guidelines
* Controlled clinical trials
* Prospective cohort studies
* Other clinically relevant peer-reviewed research when higher-level evidence is unavailable

### Rule D — Excluded Content

Exclude from evidence results:

* Editorials
* Personal narratives
* Non-scholarly commentary
* Letters without substantive research evidence
* Commercial content
* Blogs
* Forums
* Social media
* News articles
* Marketing content
* Testimonials
* Unsourced health content

Where publication type is uncertain, the system should fail conservatively rather than treating the record as high-quality evidence.

### Rule E — Duplicate Detection

Deduplicate using, in priority order:

1. PMID or source-specific identifier
2. DOI
3. Normalized title + publication year

### Rule F — Retractions and Corrections

Where source metadata supports it:

* Retracted publications must not be presented as valid clinical evidence.
* Records with relevant corrections or expressions of concern should be flagged.
* Retraction/correction status should be revalidated periodically.

### Rule G — Evidence Classification

Eligible studies should be labeled by study design.

Example:

```text
Evidence Type: Systematic Review / Meta-analysis
```

The system must not assign an evidence label that cannot be supported by publication metadata or source content.

### Important Data Architecture Principle

“Peer-reviewed” and “indexed in a reputable database” are related but not universally interchangeable.

The application should therefore use explicit, auditable eligibility rules rather than assuming every database record has identical quality characteristics.

---

## 3.4 Feature 3 — AI Abstract/Summary Generator

### Purpose

Convert source material into a concise, clinically useful summary for a Physical Therapist.

### Grounding Requirement

The LLM may summarize only content actually provided from the validated source.

Allowed grounding inputs may include:

* Title
* Abstract
* Structured abstract
* Publication metadata
* Full text only when legally and technically available
* Other verified structured metadata

The LLM must not infer unsupported numerical results, methods, recommendations, or conclusions.

### Required Summary Structure

Each article detail view should contain:

**1. Clinical Question**

What did the researchers investigate?

**2. Study Design**

Examples:

* RCT
* Systematic review
* Meta-analysis
* Cohort study
* Clinical practice guideline

**3. Population**

Summarize relevant participant characteristics when reported.

**4. Intervention / Exposure**

What intervention or clinical factor was evaluated?

**5. Comparator**

Where applicable.

**6. Key Outcomes**

What outcomes were measured?

**7. Main Findings**

Concise summary of reported results.

Include numerical effects only when explicitly available in the source context.

**8. Clinical Takeaways for a Physical Therapist**

Explain potential relevance to PT practice without converting research findings into unsupported prescriptive medical advice.

**9. Limitations / Cautions**

Include reported limitations and meaningful constraints that can be established from available source material.

**10. Source**

* Journal/publication
* Publication date
* PMID/DOI/source identifier
* Direct source link

### AI Tone

The summary must be:

* Clinical
* Neutral
* Concise
* Evidence-oriented
* Non-promotional
* Explicit about uncertainty

Avoid language such as:

> “This treatment definitely works.”

Prefer:

> “The study reported improvement in X compared with Y; applicability should be interpreted in the context of the study population, methodology, and reported limitations.”

### Hallucination Controls

The summarization system must:

* Use low-variance generation settings appropriate for factual summarization.
* Receive only validated source context.
* Never generate citations independently.
* Never fabricate sample sizes, effect sizes, statistical significance, protocols, or outcomes.
* Return “Not reported in available source information” when information is unavailable.
* Keep source identifiers outside LLM control where practical.

### Architectural Requirement

Citations and source URLs must be generated programmatically from validated database metadata—not generated by the LLM.

---

## 3.5 UI/UX Requirements

### Design Principles

* Minimal
* Clinical
* High readability
* Low cognitive load
* Desktop-first responsive web design
* Clear evidence hierarchy
* Strong source visibility

### Navigation

MVP navigation:

```text
Research Feed | Clinical Search
```

Optional lightweight filters may appear contextually.

### Article Card

Each result should display:

```text
Study Title

Evidence Type
Journal • Year
Clinical Category

AI Clinical Takeaway:
2–4 concise sentences.

[View Summary]    [Original Source]
```

### Source Trust Indicators

Every article must clearly display:

* Source database
* Publication type
* Publication year
* PMID/DOI where available
* Original source link

AI-generated content must be labeled:

> “AI-generated summary based on available source material. Verify the original publication before clinical application.”

---

# 4. NON-FUNCTIONAL & TECHNICAL CONSIDERATIONS

## 4.1 Recommended MVP Architecture

### Frontend

**Next.js + React + TypeScript**

Benefits:

* Fast MVP development
* Strong component ecosystem
* Server-side capabilities
* Easy deployment
* Good support for search-driven interfaces

### Backend

Recommended:

**Python + FastAPI**

Python is particularly suitable for:

* Biomedical data processing
* PubMed integrations
* NLP/query processing
* AI orchestration
* Data validation pipelines

Alternative:

* Node.js/Next.js server routes for a simpler single-language architecture.

### Database

For a local/private MVP:

**SQLite**

Store:

* Cached article metadata
* Query history if desired
* Feed records
* Generated summaries
* Validation state
* Source identifiers
* Ingestion timestamps

PostgreSQL can replace SQLite if the application later becomes multi-user or cloud-scale.

---

## 4.2 Verified Data Sources / APIs

### Primary — PubMed / MEDLINE

Use:

* NCBI E-utilities
* PubMed APIs/data services as permitted

Retrieve:

* PMID
* Title
* Abstract where available
* Authors
* Journal
* Publication date
* Publication type
* MeSH terms where available
* DOI where available

PubMed should be the primary MVP source because it provides structured biomedical metadata and reliable identifiers.

### PEDro

PEDro is highly relevant to Physical Therapy evidence.

Potential value:

* Physiotherapy-specific indexing
* Clinical trials
* Systematic reviews
* PEDro quality-related metadata where available

Integration must depend on permitted technical access and applicable usage terms.

Do not assume a public unrestricted production API exists.

### Cochrane Library

Highly valuable for:

* Systematic reviews
* Evidence synthesis

Integration should depend on available licensing/API/access arrangements.

### Semantic Scholar

May be considered for:

* Citation metadata
* DOI enrichment
* Related academic-paper discovery

However, it should not automatically be treated as equivalent to MEDLINE/PEDro/Cochrane for clinical evidence qualification.

If used, results must still pass strict source-validation rules.

---

## 4.3 AI/LLM Integration

Potential providers:

* OpenAI API
* Anthropic API

### Recommended Pipeline

```text
User Query
    ↓
Clinical Query Parser
    ↓
Controlled Vocabulary / Synonym Expansion
    ↓
Approved Academic API
    ↓
5-Year Filter
    ↓
Source Validation
    ↓
Publication-Type Filtering
    ↓
Deduplication
    ↓
Clinical Relevance Ranking
    ↓
Verified Metadata + Abstract
    ↓
LLM Summarization
    ↓
Structured Clinical Summary
    ↓
UI
```

### Critical Architecture Principle

```text
RETRIEVAL establishes what exists.
VALIDATION establishes what is eligible.
THE LLM explains eligible evidence.
```

The LLM must **not** determine whether a fabricated citation “looks real.”

---

## 4.4 Reliability and Failure Handling

### API Failure

If PubMed or another provider is unavailable:

* Display a clear retrieval error.
* Do not substitute general web search.
* Preserve cached validated results where appropriate.

### Missing Abstract

If no abstract is available:

* Display source metadata.
* Do not generate a detailed summary unsupported by available content.
* State:

> “Insufficient source text available for reliable AI summarization.”

### LLM Failure

If summarization fails:

* Display the validated source record normally.
* Provide access to the original source.
* Mark summary as unavailable.

Evidence retrieval must not depend on successful AI generation.

### Caching

Cache:

* Search metadata
* Validated source records
* Generated summaries

Cache key should include:

* Source identifier
* Source content/version hash where practical
* Summary prompt/schema version
* Model version where relevant

This reduces cost and prevents unnecessary regeneration.

---

## 4.5 Privacy and Security Scope

The MVP is:

* Private
* Single-user
* Not designed to store patient information
* Not intended to process PHI

The UI should explicitly discourage entering patient-identifiable information into search queries.

### Out of Scope

For MVP:

* Authentication
* User registration
* Role-based access
* Multi-tenancy
* Payments
* Subscriptions
* Enterprise security
* Patient records
* EMR/EHR integration
* PHI processing
* Clinical documentation
* Patient-specific diagnosis or treatment recommendations

Basic software hygiene remains required, including secret management, dependency maintenance, HTTPS when remotely deployed, and secure API-key handling.

---

# 5. WIREFRAME & INTERFACE ARCHITECTURE

## 5.1 Main Dashboard — Research Feed

```text
┌───────────────────────────────────────────────────────────────┐
│ PT EVIDENCE                                                   │
│ Research Feed                         Clinical Search          │
├───────────────────────────────────────────────────────────────┤
│                                                               │
│ Latest Evidence                                               │
│ Orthopedics & Pelvic Floor Rehabilitation                     │
│                                                               │
│ [All] [Orthopedics] [Pelvic Floor]                            │
│                                                               │
│ Filter: [Study Type ▼] [Date ▼]               Updated: Today │
│                                                               │
├───────────────────────────────────────────────────────────────┤
│ SYSTEMATIC REVIEW                               PELVIC FLOOR  │
│                                                               │
│ Pelvic Floor Muscle Training for...                           │
│ Journal Name • 2026 • PubMed                                  │
│                                                               │
│ CLINICAL TAKEAWAY                                             │
│ AI-generated concise summary based on validated source text.  │
│                                                               │
│ [View Summary]                         [Original Source ↗]     │
├───────────────────────────────────────────────────────────────┤
│ RANDOMIZED CONTROLLED TRIAL                     ORTHOPEDICS   │
│                                                               │
│ Exercise Intervention for...                                  │
│ Journal Name • 2025 • PubMed                                  │
│                                                               │
│ CLINICAL TAKEAWAY                                             │
│ AI-generated concise summary based on validated source text.  │
│                                                               │
│ [View Summary]                         [Original Source ↗]     │
└───────────────────────────────────────────────────────────────┘
```

---

## 5.2 Clinical Search

```text
┌───────────────────────────────────────────────────────────────┐
│ PT EVIDENCE                                                   │
│ Research Feed                         Clinical Search          │
├───────────────────────────────────────────────────────────────┤
│                                                               │
│ Search Recent Clinical Evidence                               │
│                                                               │
│ ┌───────────────────────────────────────────────────────────┐ │
│ │ e.g. Achilles tendinopathy rehabilitation             🔍 │ │
│ └───────────────────────────────────────────────────────────┘ │
│                                                               │
│ Evidence window: Last 5 years                                 │
│ Sources: Approved academic databases only                     │
│                                                               │
│ [Systematic Reviews] [RCTs] [Guidelines] [Other Studies]      │
│                                                               │
├───────────────────────────────────────────────────────────────┤
│ 18 qualifying studies                                         │
│                                                               │
│ SYSTEMATIC REVIEW                                             │
│ Study title...                                                │
│ Journal • 2025 • PMID: XXXXXXXX                               │
│                                                               │
│ Clinical takeaway...                                          │
│                                                               │
│ [View Summary]                         [Original Source ↗]     │
└───────────────────────────────────────────────────────────────┘
```

---

## 5.3 Article Detail View

```text
┌───────────────────────────────────────────────────────────────┐
│ ← Back                                                        │
│                                                               │
│ SYSTEMATIC REVIEW                                             │
│ Full Study Title                                              │
│                                                               │
│ Journal • 2025                                                │
│ Source: PubMed                                                │
│ PMID: XXXXXXXX • DOI: xx.xxxx/xxxxx                           │
│                                                               │
│ [View Original Publication ↗]                                 │
├───────────────────────────────────────────────────────────────┤
│ AI CLINICAL SUMMARY                                           │
│                                                               │
│ Clinical Question                                             │
│ ...                                                           │
│                                                               │
│ Study Design                                                  │
│ ...                                                           │
│                                                               │
│ Population                                                    │
│ ...                                                           │
│                                                               │
│ Intervention / Comparator                                     │
│ ...                                                           │
│                                                               │
│ Key Outcomes                                                  │
│ ...                                                           │
│                                                               │
│ Main Findings                                                 │
│ ...                                                           │
│                                                               │
│ Clinical Takeaways for PT                                     │
│ ...                                                           │
│                                                               │
│ Limitations / Cautions                                        │
│ ...                                                           │
├───────────────────────────────────────────────────────────────┤
│ AI-generated summary based on available source material.      │
│ Verify the original publication before clinical application.  │
└───────────────────────────────────────────────────────────────┘
```

---

# 6. FUTURE ROADMAP — PHASE 2

Phase 2 begins when the application evolves from a private research tool into a broader professional product.

## 6.1 Authentication and User Accounts

Add:

* Secure login
* Passwordless/social authentication
* User profiles
* Session management
* Role-based permissions where needed

---

## 6.2 Bookmarks and Evidence Library

Allow clinicians to:

* Save studies
* Create collections
* Tag articles
* Add personal notes
* Mark studies as read
* Build topic-specific evidence libraries

Example:

```text
My Evidence Library
├── ACL Rehabilitation
├── Pelvic Floor
├── Low Back Pain
└── Return to Sport
```

---

## 6.3 PDF Upload and Evidence Extraction

Allow users to upload legally obtained research PDFs.

AI could extract:

* PICO
* Study design
* Sample size
* Intervention details
* Outcome measures
* Results
* Limitations
* Clinical implications

PDF-derived summaries must remain grounded in the uploaded document.

---

## 6.4 Personalized Research Alerts

Users select topics such as:

```text
ACL Rehabilitation
Pelvic Floor Muscle Training
Postpartum Rehabilitation
Achilles Tendinopathy
Low Back Pain
```

System sends:

* Weekly evidence digest
* New systematic-review alerts
* New RCT alerts
* New guideline alerts

---

## 6.5 Evidence Comparison

Allow structured comparison across studies:

```text
Study A
vs.
Study B
vs.
Study C
```

Compare:

* Population
* Intervention
* Comparator
* Outcomes
* Effect estimates
* Follow-up duration
* Limitations
* Applicability

---

## 6.6 Evidence Quality Layer

Introduce richer evidence appraisal, clearly separating different concepts such as:

* Study design
* Risk of bias
* PEDro score where legitimately available
* Certainty of evidence/GRADE where reported
* Sample size
* Follow-up duration

The application should avoid collapsing these distinct concepts into an oversimplified universal “quality score.”

---

## 6.7 Commercialization Features

For a multi-user product:

* Subscription management
* Billing
* Organization/team accounts
* Usage analytics
* Administrative controls
* Privacy policy and terms
* Data retention policies
* Production monitoring
* Rate limiting
* Audit capabilities
* Expanded security controls

If future functionality introduces patient-specific data or PHI, a separate regulatory, privacy, security, and compliance assessment will be required before implementation.

---

# MVP ACCEPTANCE CRITERIA

The MVP is ready for private use when all of the following are satisfied:

1. User can view an automatically refreshed Orthopedics/Pelvic Floor research feed.
2. User can search a pathology or clinical topic.
3. Clinical Search enforces a rolling five-year publication window.
4. Every displayed evidence record originates from an approved academic-source pipeline.
5. General web content cannot enter the evidence pipeline.
6. Every study has traceable source provenance.
7. Eligible records are deduplicated.
8. AI summaries are generated only from validated source material.
9. AI summaries follow the required structured clinical format.
10. Missing information is explicitly identified rather than hallucinated.
11. Every study provides a direct source link where available.
12. Retracted studies are excluded where reliable status data is available.
13. API or LLM failures do not cause fabricated or fallback web evidence to appear.
14. The interface clearly distinguishes AI-generated summaries from original-source information.
15. Representative search testing demonstrates clinically relevant results for both Orthopedics and Pelvic Floor Rehabilitation.

# MVP DELIVERY PRIORITY

**P0 — Must Have**

* PubMed/MEDLINE retrieval
* Orthopedics/Pelvic Floor feed
* Five-year Clinical Search
* Strict source allowlisting
* Publication-type filtering
* Deduplication
* Structured AI summaries
* Original-source links
* Failure-safe hallucination controls
* Minimal responsive UI

**P1 — Should Have**

* MeSH/synonym query expansion
* Study-type filters
* Evidence-type ranking
* Retraction/correction checks
* Summary caching
* PEDro integration if technically permitted

**P2 — Later**

* Cochrane integration depending on access/licensing
* Personalized alerts
* Bookmarks
* PDF uploads
* Advanced evidence comparison
* Multi-user functionality

# PRODUCT PRINCIPLE

The defining product rule is:

> **When the system cannot establish that content meets the configured evidence and source-quality requirements, it must omit the content rather than lower the evidence standard.**

The MVP should optimize for **trustworthiness and traceability before breadth**. A smaller set of validated, clinically relevant studies is preferable to a larger set contaminated by low-quality or unverifiable information.
