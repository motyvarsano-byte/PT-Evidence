/* PT Evidence — single-page app over the validated evidence API.
   No framework: state + render functions. All records shown here have
   already passed the server's hard validation gates. */

"use strict";

const EVIDENCE_RANK = {
  "Systematic Review / Meta-analysis": 1,
  "Clinical Practice Guideline": 2,
  "Randomized Controlled Trial": 3,
  "Controlled Clinical Trial": 4,
  "Cohort Study": 5,
  "Other Study": 6,
};

const CATEGORY_LABELS = { orthopedics: "Orthopedics", pelvic_floor: "Pelvic floor" };

// PRD Rule F: a correction or expression of concern short of outright
// retraction (which never reaches here — the validator excludes it) is
// flagged, not hidden.
const CORRECTION_LABELS = {
  ExpressionOfConcernIn: "Expression of concern published",
  ErratumIn: "Erratum published",
  CorrectedAndRepublishedIn: "Corrected and republished",
  PartialRetractionIn: "Partial retraction published",
};

const SUMMARY_SECTIONS = [
  ["clinical_question", "Clinical question"],
  ["study_design", "Study design"],
  ["population", "Population"],
  ["intervention", "Intervention / exposure"],
  ["comparator", "Comparator"],
  ["key_outcomes", "Key outcomes"],
  ["main_findings", "Main findings"],
  ["clinical_takeaways", "Clinical takeaways for PT"],
  ["limitations", "Limitations / cautions"],
];

/* Inline icon set (presentation only). Stroked, currentColor, 24×24. */
const svgIcon = (inner) =>
  `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">${inner}</svg>`;

const ICONS = {
  spark: svgIcon('<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/>'),
  plus: svgIcon('<circle cx="12" cy="12" r="9"/><line x1="12" y1="8.5" x2="12" y2="15.5"/><line x1="8.5" y1="12" x2="15.5" y2="12"/>'),
  doc: svgIcon('<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><polyline points="14 3 14 9 20 9"/><line x1="8.5" y1="13" x2="15.5" y2="13"/><line x1="8.5" y1="17" x2="13" y2="17"/>'),
  ext: svgIcon('<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>'),
  shield: svgIcon('<path d="M12 3l7 3v5c0 4.5-3 7.6-7 9-4-1.4-7-4.5-7-9V6z"/><polyline points="9 12 11.4 14.4 15.5 10"/>'),
  inbox: svgIcon('<path d="M22 12h-6l-2 3h-4l-2-3H2"/><path d="M5.5 5.5 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.5-6.5A2 2 0 0 0 16.7 4H7.3a2 2 0 0 0-1.8 1.5z"/>'),
  funnel: svgIcon('<polygon points="21 4 3 4 10 12.5 10 19 14 21 14 12.5 21 4"/>'),
  notice: {
    info: svgIcon('<circle cx="12" cy="12" r="9"/><line x1="12" y1="11.5" x2="12" y2="16"/><line x1="12" y1="8" x2="12.01" y2="8"/>'),
    warn: svgIcon('<path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><line x1="12" y1="9.5" x2="12" y2="13.5"/><line x1="12" y1="17" x2="12.01" y2="17"/>'),
    error: svgIcon('<circle cx="12" cy="12" r="9"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/>'),
  },
};

const state = {
  view: "feed",
  feed: { category: "", days: "", type: "", items: [], loaded: false },
  search: { q: "", type: "", items: [], searched: false, windowText: "", protocolQ: "" },
  refreshing: false,
};

const $ = (sel) => document.querySelector(sel);

function esc(text) {
  const div = document.createElement("div");
  div.textContent = text == null ? "" : String(text);
  // innerHTML escapes & < > but not quotes; esc() is also used inside
  // attribute values (data-pmid="…", href="…"), where a quote breaks out.
  return div.innerHTML.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

async function api(path, options) {
  const resp = await fetch(path, options);
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    const detail = body.detail || `Request failed (${resp.status})`;
    throw new Error(detail);
  }
  return body;
}

/* ------------------------------------------------------------ shared UI */

function pyramidGlyph(evidenceClass) {
  const rank = EVIDENCE_RANK[evidenceClass] || 6;
  const widths = [9, 13, 17, 21, 25, 29];
  const bars = widths
    .map((w, i) => `<span style="width:${w}px" class="${i === rank - 1 ? "lit" : ""}"></span>`)
    .join("");
  return `<span class="pyramid" style="--rail: var(--ev-${rank})" title="Evidence hierarchy — level ${rank} of 6" aria-hidden="true">${bars}</span>`;
}

function takeawayHtml(text) {
  return text
    ? `<div class="takeaway"><span class="label">${ICONS.spark}AI clinical takeaway</span>${esc(text)}</div>`
    : `<p class="takeaway-none">${ICONS.plus}Summary not generated yet</p>`;
}

function cardHtml(item, { showCategory }) {
  const rank = EVIDENCE_RANK[item.evidence_class] || 6;

  const metaText = [
    item.journal ? esc(item.journal) : "",
    item.year ? esc(item.year) : "",
    esc(item.source),
  ].filter(Boolean)
   .map((part, i) => `${i ? '<span class="sep">·</span>' : ""}<span>${part}</span>`)
   .join("");

  const ids = [
    `<span class="id">PMID ${esc(item.pmid)}</span>`,
    item.doi ? `<span class="id">DOI ${esc(item.doi)}</span>` : "",
  ].filter(Boolean).join("");

  const meta = metaText + (ids ? `${metaText ? '<span class="sep">·</span>' : ""}${ids}` : "");

  const takeaway = takeawayHtml(item.ai_takeaway);

  const catTag = showCategory && item.category
    ? `<span class="cat-tag cat-${esc(item.category)}">${esc(CATEGORY_LABELS[item.category] || item.category)}</span>`
    : "";

  const correctionNotice = item.correction_flag
    ? notice("warn", `<strong>${esc(CORRECTION_LABELS[item.correction_flag] || "Correction published")}.</strong> Review the original publication for the current status before relying on this record.`)
    : "";

  return `
  <article class="card" data-level="${rank}" style="animation-delay:${Math.min(item._i * 45, 400)}ms">
    <div class="card-body">
      <div class="card-top">
        <span class="evidence">
          ${pyramidGlyph(item.evidence_class)}
          <span class="evidence-meta">
            <span class="evidence-label">${esc(item.evidence_class)}</span>
            <span class="evidence-level">L${rank}</span>
          </span>
        </span>
        ${catTag}
      </div>
      <h2 class="card-title"><button data-pmid="${esc(item.pmid)}">${esc(item.title)}</button></h2>
      <div class="card-meta">${meta}</div>
      ${correctionNotice}
      ${takeaway}
      <div class="card-actions">
        <button class="btn btn-small btn-primary" data-pmid="${esc(item.pmid)}">${ICONS.doc}View summary</button>
        <a class="btn btn-small btn-link" href="${esc(item.url)}" target="_blank" rel="noopener">Original source ${ICONS.ext}</a>
      </div>
    </div>
  </article>`;
}

function renderList(container, items, { showCategory }) {
  items.forEach((item, i) => (item._i = i));
  container.innerHTML = items.map((item) => cardHtml(item, { showCategory })).join("");
  container.querySelectorAll("button[data-pmid]").forEach((btn) =>
    btn.addEventListener("click", () => openDetail(btn.dataset.pmid, btn))
  );
}

function skeletons(n) {
  return Array.from({ length: n }, () => '<div class="skeleton"></div>').join("");
}

function notice(kind, html, withSpinner = false) {
  const lead = withSpinner ? '<div class="spinner"></div>' : (ICONS.notice[kind] || "");
  return `<div class="notice ${kind}">${lead}<div>${html}</div></div>`;
}

/* ------------------------------------------------------------ navigation */

function setView(view) {
  state.view = view;
  $("#view-feed").hidden = view !== "feed";
  $("#view-search").hidden = view !== "search";
  document.querySelectorAll(".nav-tab").forEach((tab) => {
    const on = tab.dataset.nav === view;
    tab.classList.toggle("is-active", on);
    tab.setAttribute("aria-pressed", on ? "true" : "false");
  });
  if (view === "search") $("#search-input").focus();
}

document.querySelectorAll("[data-nav]").forEach((el) =>
  el.addEventListener("click", (event) => {
    event.preventDefault();
    setView(el.dataset.nav);
  })
);

/* ------------------------------------------------------------ status */

async function loadStatus() {
  try {
    const status = await api("/api/status");
    const el = $("#ai-status");
    if (status.ai === "ready") {
      el.textContent = "AI summaries: on";
      el.className = "trust-item ready";
    } else {
      el.textContent = "AI summaries: key missing";
      el.className = "trust-item off";
      el.title = "Set GEMINI_API_KEY (see README) to enable AI clinical summaries.";
    }
    const select = $("#feed-type");
    Object.keys(EVIDENCE_RANK).forEach((cls) => {
      const opt = document.createElement("option");
      opt.value = cls;
      opt.textContent = cls;
      select.appendChild(opt);
    });
  } catch {
    $("#ai-status").textContent = "AI: unavailable";
  }
}

/* ------------------------------------------------------------ feed */

function fmtRefresh(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  return `Updated ${d.toLocaleDateString()} ${d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
}

async function loadFeed({ autoRefresh = true } = {}) {
  const list = $("#feed-list");
  const noticeEl = $("#feed-notice");
  list.innerHTML = skeletons(3);
  try {
    const params = new URLSearchParams();
    if (state.feed.category) params.set("category", state.feed.category);
    if (state.feed.days) params.set("days", state.feed.days);
    if (state.feed.type) params.set("evidence_class", state.feed.type);
    const data = await api(`/api/feed?${params}`);
    $("#feed-updated").textContent = fmtRefresh(data.last_refresh);

    const noFiltersActive = !state.feed.category && !state.feed.days && !state.feed.type;
    if (autoRefresh && data.stale && noFiltersActive && !state.refreshing) {
      refreshFeed({ auto: true });
      return;
    }

    noticeEl.innerHTML = "";
    if (data.items.length === 0) {
      list.innerHTML = "";
      noticeEl.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">${ICONS.inbox}</div>
          <p class="empty-title">No studies in the feed yet.</p>
          <p>${data.stale
            ? 'Use <strong>Refresh feed</strong> to retrieve the latest validated research from PubMed.'
            : "No validated studies match the current filters. Broaden the study type or date window."}</p>
        </div>`;
      return;
    }
    renderList(list, data.items, { showCategory: true });
  } catch (err) {
    list.innerHTML = "";
    noticeEl.innerHTML = notice(
      "error",
      `<strong>Feed unavailable.</strong> ${esc(err.message)}`
    );
  }
}

async function refreshFeed({ auto = false } = {}) {
  if (state.refreshing) return;
  state.refreshing = true;
  const btn = $("#btn-refresh");
  const btnDefault = btn.innerHTML;
  btn.disabled = true;
  btn.setAttribute("aria-busy", "true");
  btn.innerHTML = `<span class="spinner"></span>${auto ? "Retrieving…" : "Refreshing…"}`;
  $("#feed-notice").innerHTML = notice(
    "info",
    auto
      ? "Retrieving the latest validated research from PubMed — first load can take up to a minute."
      : "Refreshing feed from PubMed…",
    true
  );
  $("#feed-list").innerHTML = skeletons(3);
  try {
    const result = await api("/api/refresh", { method: "POST" });
    const total = Object.values(result.new).reduce((a, b) => a + b, 0);
    $("#feed-notice").innerHTML = total > 0
      ? notice("info", `${total} new stud${total === 1 ? "y" : "ies"} added to the feed.`)
      : "";
  } catch (err) {
    $("#feed-notice").innerHTML = notice(
      "error",
      `<strong>PubMed retrieval failed — feed not updated.</strong> Cached validated results are still shown. ${esc(err.message)}`
    );
  } finally {
    state.refreshing = false;
    btn.disabled = false;
    btn.removeAttribute("aria-busy");
    btn.innerHTML = btnDefault;
    await loadFeed({ autoRefresh: false });
  }
}

$("#btn-refresh").addEventListener("click", () => refreshFeed());

$("#category-chips").addEventListener("click", (event) => {
  const chip = event.target.closest(".chip");
  if (!chip) return;
  state.feed.category = chip.dataset.category;
  $("#category-chips").querySelectorAll(".chip").forEach((c) => {
    const on = c === chip;
    c.classList.toggle("is-active", on);
    c.setAttribute("aria-pressed", on ? "true" : "false");
  });
  loadFeed({ autoRefresh: false });
});

$("#feed-type").addEventListener("change", (event) => {
  state.feed.type = event.target.value;
  loadFeed({ autoRefresh: false });
});

$("#feed-days").addEventListener("change", (event) => {
  state.feed.days = event.target.value;
  loadFeed({ autoRefresh: false });
});

/* ------------------------------------------------------------ search */

async function runSearch() {
  const q = $("#search-input").value.trim();
  if (!q) return;
  state.search.q = q;
  state.search.searched = true;
  const list = $("#search-list");
  const noticeEl = $("#search-notice");
  $("#search-count").textContent = "";
  noticeEl.innerHTML = notice("info", `Searching PubMed for “${esc(q)}” — last 5 years, validated sources only…`, true);
  list.innerHTML = skeletons(3);
  try {
    const params = new URLSearchParams({ q });
    if (state.search.type) params.set("evidence_class", state.search.type);
    const data = await api(`/api/search?${params}`);
    noticeEl.innerHTML = "";
    $("#search-count").textContent =
      `${data.count} qualifying stud${data.count === 1 ? "y" : "ies"} · window ${data.window_start} → ${data.window_end}`;
    if (data.items.length === 0) {
      list.innerHTML = "";
      $("#protocol-panel").innerHTML = "";
      state.search.protocolQ = "";
      noticeEl.innerHTML = `
        <div class="empty-state">
          <div class="empty-icon">${ICONS.funnel}</div>
          <p class="empty-title">No qualifying evidence meeting the current source, date, and quality criteria was found.</p>
          <p>Lower-quality web content is never substituted. Try broader clinical terminology or remove the study-type filter.</p>
        </div>`;
      return;
    }
    renderList(list, data.items, { showCategory: false });

    // The treatment panel describes the pathology, not the study-type chip,
    // so switching filters re-ranks the list without re-reading protocols.
    if (state.search.protocolQ !== q) {
      state.search.protocolQ = q;
      loadProtocol(q);
    }
  } catch (err) {
    list.innerHTML = "";
    $("#protocol-panel").innerHTML = "";
    state.search.protocolQ = "";
    noticeEl.innerHTML = notice(
      "error",
      `<strong>PubMed retrieval failed.</strong> ${esc(err.message)} No fallback web results are shown.`
    );
  }
}

$("#search-form").addEventListener("submit", (event) => {
  event.preventDefault();
  runSearch();
});

/* Search field clear affordance — appears only when there is text, and
   returns the view to its initial invitation rather than blank space. */
const INITIAL_SEARCH_NOTICE = $("#search-notice").innerHTML;

function syncSearchClear() {
  $("#search-clear").classList.toggle("is-visible", $("#search-input").value.length > 0);
}

function clearSearch() {
  const input = $("#search-input");
  input.value = "";
  syncSearchClear();
  input.focus();
  state.search.q = "";
  state.search.searched = false;
  state.search.protocolQ = "";
  $("#search-count").textContent = "";
  $("#search-list").innerHTML = "";
  $("#protocol-panel").innerHTML = "";
  $("#search-notice").innerHTML = INITIAL_SEARCH_NOTICE;
}

$("#search-input").addEventListener("input", syncSearchClear);
$("#search-clear").addEventListener("click", clearSearch);
$("#search-input").addEventListener("keydown", (event) => {
  if (event.key === "Escape" && $("#search-input").value) {
    event.preventDefault();
    clearSearch();
  }
});

$("#search-type-chips").addEventListener("click", (event) => {
  const chip = event.target.closest(".chip");
  if (!chip) return;
  state.search.type = chip.dataset.type;
  $("#search-type-chips").querySelectorAll(".chip").forEach((c) => {
    const on = c === chip;
    c.classList.toggle("is-active", on);
    c.setAttribute("aria-pressed", on ? "true" : "false");
  });
  if (state.search.searched) runSearch();
});

/* --------------------------------------------- treatment methods panel

   Treatments the retrieved studies actually report, grouped by method. Every
   value shown here has passed the server's deterministic grounding check
   (app/protocols/grounding.py): the model had to quote the abstract, and any
   number it could not support was blanked before it ever reached this file.
   Figures are published PMC figures shown with their original captions —
   nothing on this panel is generated imagery. */

const NOT_REPORTED = "Not reported in available source information.";

const CLASS_ABBREV = {
  "Systematic Review / Meta-analysis": "SR",
  "Clinical Practice Guideline": "Guideline",
  "Randomized Controlled Trial": "RCT",
  "Controlled Clinical Trial": "CCT",
  "Cohort Study": "Cohort",
  "Other Study": "Study",
};

/* "Study" pluralises to "Studies", not "Studys". */
function plural(word, n) {
  if (n === 1) return word;
  return word.endsWith("y") ? `${word.slice(0, -1)}ies` : `${word}s`;
}

function mixSummary(mix) {
  return Object.entries(mix)
    .sort((a, b) => (EVIDENCE_RANK[a[0]] || 9) - (EVIDENCE_RANK[b[0]] || 9))
    .map(([cls, n]) => `${n} ${esc(plural(CLASS_ABBREV[cls] || cls, n))}`)
    .join(" · ");
}

/* A blanked value reads the same whether the source was silent or the
   grounding check rejected what the model said. Only the second case is
   worth explaining, so only it gets the marker. */
function valueHtml(value, wasDropped) {
  if (value === NOT_REPORTED) {
    const title = wasDropped
      ? "Removed by the grounding check — the value was not supported by the quoted source text."
      : "The source abstract does not report this.";
    return `<span class="dose-none${wasDropped ? " was-dropped" : ""}" title="${esc(title)}">Not reported in source</span>`;
  }
  return esc(value);
}

function doseRowHtml(row) {
  const dropped = new Set(row.dropped_fields || []);
  const quote = (row.evidence_spans || [])
    .map((span) => `<span class="quote-span">“${esc(span)}”</span>`)
    .join("");

  // A row with neither a dose nor a duration would otherwise be two
  // identical "Not reported" chips side by side — noise that buries the rows
  // that DO carry a protocol. Say it once, quietly, and move on.
  const noProtocol = row.dosage === NOT_REPORTED && row.duration === NOT_REPORTED;
  const main = noProtocol
    ? `<span class="dose-none${dropped.size ? " was-dropped" : ""}" title="${esc(
        dropped.size
          ? "Removed by the grounding check — the value was not supported by the quoted source text."
          : "This abstract states the treatment but not how it was dosed.")}">No protocol detail in this abstract</span>`
    : `<span class="dose-value">${valueHtml(row.dosage, dropped.has("dosage"))}</span>
       <span class="dose-duration">${valueHtml(row.duration, dropped.has("duration"))}</span>`;

  return `
  <li class="dose-row${noProtocol ? " is-thin" : ""}" data-level="${EVIDENCE_RANK[row.evidence_class] || 6}">
    <div class="dose-main">${main}</div>
    ${row.reported_effect !== NOT_REPORTED
      ? `<p class="dose-effect">${esc(row.reported_effect)}</p>` : ""}
    <div class="dose-source">
      <span class="dose-badge">${esc(CLASS_ABBREV[row.evidence_class] || row.evidence_class)}</span>
      <span class="dose-year">${esc(row.year || "")}</span>
      <a href="${esc(row.url)}" target="_blank" rel="noopener">PMID ${esc(row.pmid)} ${ICONS.ext}</a>
    </div>
    ${quote ? `<details class="dose-quote"><summary>Quoted from the abstract</summary>${quote}</details>` : ""}
  </li>`;
}

/* Two visually distinct kinds of card, on purpose: an academic PMC figure
   (teal, matches the rest of the evidence panel) and a non-clinical
   illustration (amber warning treatment, an explicit "not from a study"
   flag). A clinician must be able to tell which is which at a glance —
   never by reading the fine print. */
function figureHtml(figure) {
  if (!figure) return "";

  if (!figure.is_academic) {
    const license = figure.license
      ? esc(figure.license)
      : '<span class="lic-unknown">No license declared</span>';
    return `
    <figure class="method-figure is-illustration">
      <div class="illustration-flag">${ICONS.notice.warn}<span>Illustration — not from a clinical study</span></div>
      <img src="${esc(figure.image_url)}" alt="Illustration from ${esc(figure.source_name)}" loading="lazy">
      <figcaption>
        <p class="fig-caption">${esc(figure.caption)}</p>
        <p class="fig-prov">
          Source: ${esc(figure.source_name)}<span class="sep">·</span>${license}
          <span class="sep">·</span><a href="${esc(figure.article_url)}" target="_blank" rel="noopener">View original ${ICONS.ext}</a>
        </p>
      </figcaption>
    </figure>`;
  }

  const origin = figure.from_result_set
    ? "From one of the studies above"
    : "From another PMC article on this topic";
  // Never claim a license that was not verified against the PMC OA service.
  const license = figure.license
    ? esc(figure.license)
    : '<span class="lic-unknown">No open license declared in PMC</span>';

  return `
  <figure class="method-figure">
    <img src="${esc(figure.image_url)}" alt="Figure from PMC${esc(figure.source_id)}" loading="lazy">
    <figcaption>
      ${figure.has_steps ? '<span class="steps-tag">Step-by-step</span>' : ""}
      <p class="fig-caption">${esc(figure.caption)}</p>
      <p class="fig-prov">
        ${esc(origin)}<span class="sep">·</span>PMC${esc(figure.source_id)}<span class="sep">·</span>${license}
        <span class="sep">·</span><a href="${esc(figure.article_url)}" target="_blank" rel="noopener">Source article ${ICONS.ext}</a>
      </p>
    </figcaption>
  </figure>`;
}

function methodHtml(method, index, awaitsFigure) {
  const rank = method.top_rank || 6;
  const open = index === 0;
  return `
  <article class="method" data-level="${rank}" data-method="${esc(method.name)}">
    <button class="method-head" aria-expanded="${open}">
      ${pyramidGlyph(Object.keys(method.evidence_mix).sort(
        (a, b) => (EVIDENCE_RANK[a] || 9) - (EVIDENCE_RANK[b] || 9))[0])}
      <span class="method-name">${esc(method.name)}</span>
      <span class="method-support">${method.study_count} stud${method.study_count === 1 ? "y" : "ies"}
        <span class="sep">·</span>${mixSummary(method.evidence_mix)}</span>
      <svg class="icon chev" viewBox="0 0 24 24" aria-hidden="true"><polyline points="6 9 12 15 18 9"/></svg>
    </button>
    <div class="method-body"${open ? "" : " hidden"}>
      <p class="dose-head">Protocol as reported by each study</p>
      <ul class="dose-list">${method.rows.map(doseRowHtml).join("")}</ul>
      <div class="figure-slot">${awaitsFigure
        ? '<p class="figure-pending">Looking for an illustration of this treatment…</p>' : ""}</div>
    </div>
  </article>`;
}

/* Figures are requested one method at a time, after the evidence is already
   on screen. Open-i is the flakiest dependency in the app — a lookup was
   measured taking 79.8s before failing — and a picture must never be the
   reason a clinician waits for, or loses, the protocol itself. Sequential,
   because the server throttles its calls to NLM anyway. */
async function loadFigures(query, methodNames) {
  for (const name of methodNames) {
    if (state.search.protocolQ !== query) return;
    const slot = document.querySelector(
      `.method[data-method="${CSS.escape(name)}"] .figure-slot`
    );
    if (!slot) continue;
    try {
      const { figure } = await api(
        `/api/protocol/figure?${new URLSearchParams({ q: query, method: name })}`
      );
      slot.innerHTML = figure ? figureHtml(figure) : "";
    } catch {
      slot.innerHTML = "";
    }
  }
}

function renderProtocol(data) {
  const el = $("#protocol-panel");

  if (data.status === "no_api_key") { el.innerHTML = ""; return; }
  if (data.status === "rate_limited") {
    el.innerHTML = notice("warn",
      "<strong>Treatment extraction hit the AI request quota.</strong> " +
      "Re-run this search in a minute. The validated studies below are unaffected.");
    return;
  }
  if (data.status !== "ok" || data.methods.length === 0) {
    el.innerHTML = notice("info",
      "<strong>No treatment protocols to show.</strong> The abstracts retrieved for this " +
      "search do not describe a treatment or exercise programme in enough detail to report " +
      "one without inventing it. The studies below are unaffected.");
    return;
  }

  const awaits = new Set(data.figure_methods || []);

  el.innerHTML = `
  <section class="protocols">
    <div class="protocols-head">
      <h2>Treatment methods &amp; exercises</h2>
      <p>Read from the abstracts of ${data.studies_considered} retrieved studies. Every dose is
      quoted from one study and links to it — values the source did not support were removed,
      not guessed.</p>
    </div>
    ${data.methods.map((m, i) => methodHtml(m, i, awaits.has(m.name))).join("")}
    <p class="protocols-foot">${ICONS.shield}<span>Protocol details are extracted from validated
    source abstracts and verified against them. Figures are real photographs or diagrams — never
    generated — preferably from the PMC article itself; when none exists, a non-clinical
    illustration is shown instead and clearly labelled as such, with its source. Verify the
    original publication before clinical application.</span></p>
  </section>`;

  el.querySelectorAll(".method-head").forEach((head) =>
    head.addEventListener("click", () => {
      const open = head.getAttribute("aria-expanded") === "true";
      head.setAttribute("aria-expanded", open ? "false" : "true");
      head.nextElementSibling.hidden = open;
    })
  );

  if (awaits.size) loadFigures(data.query, data.figure_methods);
}

async function loadProtocol(q) {
  const el = $("#protocol-panel");
  el.innerHTML = `
    <div class="protocols-loading">
      <div class="spinner"></div>
      <div><strong>Reading treatment protocols from the retrieved abstracts…</strong>
      <span>Each study is read separately so no protocol can be attributed to the wrong source.</span></div>
    </div>`;
  try {
    const data = await api(`/api/protocol?${new URLSearchParams({ q })}`);
    if (state.search.q === q) renderProtocol(data);
  } catch {
    // The treatment panel is additive: if it fails, the validated study list
    // stands on its own rather than the whole search reporting an error.
    if (state.search.q === q) el.innerHTML = "";
  }
}

/* ------------------------------------------------------------ detail */

function provenanceHtml(article) {
  const rows = [
    ["Journal", article.journal ? `${esc(article.journal)}${article.year ? " · " + esc(article.year) : ""}` : esc(article.year || "")],
    ["Authors", article.authors && article.authors.length
      ? esc(article.authors.slice(0, 6).join(", ")) + (article.authors.length > 6 ? " et al." : "")
      : ""],
    ["Source", `${esc(article.source)} (approved academic database)`],
    ["PMID", `<span class="id">${esc(article.pmid)}</span>`],
    ["DOI", article.doi ? `<span class="id">${esc(article.doi)}</span>` : ""],
  ].filter(([, v]) => v);

  return `
  <div class="provenance">
    ${rows.map(([k, v]) => `<div class="row"><span class="k">${k}</span><span class="v">${v}</span></div>`).join("")}
    <div class="row"><span class="k"></span>
      <a class="source-link" href="${esc(article.url)}" target="_blank" rel="noopener">View original publication ${ICONS.ext}</a>
    </div>
  </div>`;
}

function summaryHtml(summary) {
  return `
  <div class="summary-grid">
    ${SUMMARY_SECTIONS.map(([key, label]) => `
      <div class="summary-item">
        <h3>${label}</h3>
        <p>${esc(summary[key])}</p>
      </div>`).join("")}
  </div>
  <div class="ai-disclaimer">${ICONS.shield}<span>AI-generated summary based on available source material.
  Verify the original publication before clinical application.</span></div>`;
}

let lastFocused = null;

async function openDetail(pmid, trigger, { pushHistory = true } = {}) {
  const overlay = $("#detail-overlay");
  const body = $("#detail-body");
  lastFocused = trigger || document.activeElement;
  overlay.hidden = false;
  // The open study is a history entry, so Back closes the panel and returns
  // to the list — on a phone especially, Back is the reflex for "go back to
  // the results", and without this it would leave the app entirely. Opening
  // from an existing #study/<pmid> URL is already that entry, so it does not
  // push a second one.
  if (pushHistory) {
    history.pushState({ detail: pmid }, "", `#study/${encodeURIComponent(pmid)}`);
  } else {
    history.replaceState({ detail: pmid }, "", location.hash);
  }
  document.body.style.overflow = "hidden";
  $(".detail-close").focus();
  body.innerHTML = '<div class="gen-state"><div class="spinner"></div>Loading validated source record…</div>';

  let article;
  try {
    article = await api(`/api/article/${encodeURIComponent(pmid)}`);
  } catch (err) {
    body.innerHTML = notice("error", `<strong>Could not load this record.</strong> ${esc(err.message)}`);
    return;
  }

  const correctionNotice = article.correction_flag
    ? notice("warn", `<strong>${esc(CORRECTION_LABELS[article.correction_flag] || "Correction published")}.</strong> Review the original publication for the current status before relying on this record.`)
    : "";

  body.innerHTML = `
    <div class="detail-evidence">
      ${pyramidGlyph(article.evidence_class)}
      <span class="evidence-label">${esc(article.evidence_class)}</span>
      <span class="evidence-level">L${EVIDENCE_RANK[article.evidence_class] || 6}</span>
    </div>
    <h2 class="detail-title" id="detail-title">${esc(article.title)}</h2>
    ${provenanceHtml(article)}
    ${correctionNotice}
    <div class="section-label">AI clinical summary</div>
    <div id="detail-summary">
      <div class="gen-state"><div class="spinner"></div>
        Generating a grounded summary from the source abstract — this can take up to a minute the first time.
      </div>
    </div>
    ${article.abstract ? `
      <div class="section-label">Source abstract (verbatim from PubMed)</div>
      <div class="abstract-block">${esc(article.abstract)}</div>` : ""}
  `;

  const summaryEl = $("#detail-summary");
  try {
    const result = await api(`/api/article/${encodeURIComponent(pmid)}/summary`);
    if (result.status === "ok") {
      summaryEl.innerHTML = summaryHtml(result.summary);
      updateCardTakeaway(pmid, result.summary.takeaway);
    } else if (result.status === "no_abstract") {
      summaryEl.innerHTML = notice("warn",
        "<strong>Insufficient source text available for reliable AI summarization.</strong> " +
        "This record has no abstract; review the original publication directly.");
    } else if (result.status === "no_api_key") {
      summaryEl.innerHTML = notice("warn",
        "<strong>AI summaries are not configured.</strong> Set <code>GEMINI_API_KEY</code> " +
        "(see README) and restart the app to enable grounded clinical summaries. " +
        "The validated source record above is unaffected.");
    } else if (result.status === "rate_limited") {
      summaryEl.innerHTML = notice("warn",
        "<strong>AI request quota reached.</strong> The free Gemini tier limits how many " +
        "summaries can be generated per minute. Reopen this study in a minute to generate it — " +
        "the validated source record above is unaffected.");
    } else {
      summaryEl.innerHTML = notice("error",
        "<strong>AI summarization failed.</strong> The validated source record is still shown — " +
        "use the original publication link above. Try again later.");
    }
  } catch (err) {
    summaryEl.innerHTML = notice("error",
      `<strong>AI summarization failed.</strong> ${esc(err.message)}`);
  }
}

function updateCardTakeaway(pmid, takeaway) {
  // A summary was just generated: patch the matching card's takeaway in
  // place, so the list behind the panel updates without a jarring reload.
  const cards = new Set();
  document.querySelectorAll(`[data-pmid="${CSS.escape(pmid)}"]`).forEach((el) => {
    const card = el.closest(".card");
    if (card) cards.add(card);
  });
  cards.forEach((card) => {
    const slot = card.querySelector(".takeaway, .takeaway-none");
    if (slot) slot.outerHTML = takeawayHtml(takeaway);
  });
}

/* Dismiss the panel. Closing via the button or Escape rewinds the history
   entry that opening pushed; closing *because* of Back must not rewind
   again, or it would step back twice. */
function closeDetail({ fromHistory = false } = {}) {
  const overlay = $("#detail-overlay");
  if (overlay.hidden) return;
  overlay.hidden = true;
  document.body.style.overflow = "";
  if (lastFocused && typeof lastFocused.focus === "function") lastFocused.focus();
  lastFocused = null;
  if (!fromHistory && history.state && history.state.detail) history.back();
}

document.querySelectorAll("[data-close]").forEach((el) =>
  el.addEventListener("click", () => closeDetail())
);

window.addEventListener("popstate", () => {
  if (!$("#detail-overlay").hidden) closeDetail({ fromHistory: true });
});

/* A reloaded or pasted #study/<pmid> link opens that study. Pasting the URL
   into an already-open tab is a same-document navigation — it fires
   hashchange, never a reload — so the boot-time check alone would miss it.
   Closing is left to popstate; this only ever opens. */
function openDetailFromHash({ cold = false } = {}) {
  const match = /^#study\/(.+)$/.exec(location.hash);
  if (!match || !$("#detail-overlay").hidden) return;
  const pmid = decodeURIComponent(match[1]);
  if (cold) {
    // Landing directly on a study link: rewrite this entry as the feed and
    // push the study on top, so Back lands on the feed instead of leaving
    // the app. A pasted hash already made its own entry, so it only needs
    // the state attached.
    history.replaceState(null, "", location.pathname);
    openDetail(pmid, null, { pushHistory: true });
  } else {
    openDetail(pmid, null, { pushHistory: false });
  }
}

window.addEventListener("hashchange", () => openDetailFromHash());

/* Focusable elements inside a container, in DOM order, visible only. */
function focusablesIn(container) {
  return Array.from(container.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
  )).filter((el) => el.offsetWidth > 0 || el.offsetHeight > 0 || el === document.activeElement);
}

document.addEventListener("keydown", (event) => {
  const overlayOpen = !$("#detail-overlay").hidden;

  // While the article panel is open it is a true modal: Escape closes it,
  // and Tab is trapped inside so keyboard focus never drifts to the page.
  if (overlayOpen) {
    if (event.key === "Escape") {
      closeDetail();
    } else if (event.key === "Tab") {
      const list = focusablesIn($(".detail-panel"));
      if (list.length === 0) return;
      const first = list[0];
      const last = list[list.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
    return;
  }

  // Not in the modal: "/" jumps to Clinical Search, unless already typing.
  if (event.key === "/" && !event.metaKey && !event.ctrlKey && !event.altKey) {
    const t = event.target;
    const typing = t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" ||
      t.tagName === "SELECT" || t.isContentEditable);
    if (typing) return;
    event.preventDefault();
    setView("search");
  }
});

/* ------------------------------------------------------------ boot */

loadStatus();
loadFeed();
openDetailFromHash({ cold: true });
