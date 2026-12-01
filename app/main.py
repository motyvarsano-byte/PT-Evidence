"""FastAPI application: JSON API + static UI shell.

All evidence flows through the validated pipeline (app.pipeline). A PubMed
outage returns an explicit 502 — the API never substitutes web content or
fabricated records (PRD §4.4).
"""
from __future__ import annotations

import base64
import os
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from .evidence.models import Article
from .pipeline import CATEGORIES, refresh_feed, revalidate_cached_articles, run_search
from .protocols.service import build_panel, figure_for_method
from .store import Store
from .summarizer import Summarizer, summary_cache_key

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
FEED_STALE_HOURS = 24
WINDOW_YEARS = 5
HEALTH_PATH = "/healthz"
# NCBI is queried over GET: an unbounded query becomes an unbounded URL.
MAX_QUERY_LENGTH = 500

# PRD Rule F: outright retraction is rejected before a record ever reaches
# here (validator REJECT_RETRACTED); these are the weaker "should be flagged"
# signals — a correction or expression of concern that doesn't disqualify the
# record but the clinician should know about. Ordinary discourse reftypes
# (CommentIn/CommentOn, a citation from an unrelated paper) are deliberately
# excluded so the flag stays meaningful.
_CORRECTION_FLAG_REFTYPES = (
    "ExpressionOfConcernIn",
    "ErratumIn",
    "CorrectedAndRepublishedIn",
    "PartialRetractionIn",
)


def _correction_flag(article: Article) -> str | None:
    for reftype in _CORRECTION_FLAG_REFTYPES:
        if reftype in article.correction_reftypes:
            return reftype
    return None


def _add_basic_auth(app: FastAPI) -> None:
    """Gate every request behind HTTP Basic Auth, but only when both
    APP_USERNAME and APP_PASSWORD are set. The PRD scopes authentication out
    for local, single-user use (§4.5) — that assumption holds on localhost,
    not once the app is reachable beyond it (a tunnel, a hosted deploy), where
    an unauthenticated instance is reachable by anyone with the URL. Unset by
    default so local development is unaffected."""
    username = os.environ.get("APP_USERNAME")
    password = os.environ.get("APP_PASSWORD")
    if not username or not password:
        # Silence here would be the dangerous outcome: a hosted deploy that
        # was meant to be password-protected but quietly went public, with
        # every AI summary billed to the owner's key. Say so at startup.
        if os.environ.get("RENDER") or os.environ.get("PORT"):
            print(
                "WARNING: PT Evidence is running WITHOUT a password. "
                "Anyone with the URL can use it and consume your Gemini quota. "
                "Set APP_USERNAME and APP_PASSWORD to require a login.",
                flush=True,
            )
        return
    print(f"PT Evidence: password protection ON (user '{username}').", flush=True)

    challenge = Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="PT Evidence"'})

    @app.middleware("http")
    async def require_basic_auth(request, call_next):
        if request.url.path == HEALTH_PATH:
            # Render's health probe cannot send credentials; /healthz
            # returns a constant and exposes nothing.
            return await call_next(request)
        scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "basic" and credentials:
            try:
                supplied_user, _, supplied_pass = base64.b64decode(credentials).decode("utf-8").partition(":")
            except (ValueError, UnicodeDecodeError):
                supplied_user = supplied_pass = ""
            # Compare bytes: compare_digest raises TypeError on non-ASCII str,
            # which used to turn a bad login attempt into a 500.
            if secrets.compare_digest(supplied_user.encode("utf-8"), username.encode("utf-8")) and                     secrets.compare_digest(supplied_pass.encode("utf-8"), password.encode("utf-8")):
                return await call_next(request)
        return challenge


def _serialize(article: Article, evidence_class: str, category: str | None,
               store: Store, summarizer: Summarizer) -> dict:
    cached = store.get_summary(
        article.pmid, cache_key=summary_cache_key(article, model=summarizer.model)
    )
    return {
        "pmid": article.pmid,
        "title": article.title,
        "journal": article.journal or article.journal_iso,
        "year": article.year,
        "pub_date": article.pub_date,
        "evidence_class": evidence_class,
        "category": category,
        "doi": article.doi,
        "authors": article.authors,
        "source": article.source,
        "url": article.url,
        "has_abstract": bool(article.abstract.strip()),
        "ai_takeaway": (cached or {}).get("takeaway"),
        "correction_flag": _correction_flag(article),
    }


def _feed_is_stale(last_refresh: str | None) -> bool:
    if not last_refresh:
        return True
    try:
        return datetime.now() - datetime.fromisoformat(last_refresh) > timedelta(
            hours=FEED_STALE_HOURS
        )
    except ValueError:
        return True


def create_app(
    store: Store, pubmed, summarizer: Summarizer, extractor=None, figure_source=None
) -> FastAPI:
    app = FastAPI(title="PT Evidence", docs_url=None, redoc_url=None)
    _add_basic_auth(app)

    @app.get(HEALTH_PATH)
    def healthz():
        return {"ok": True}

    @app.get("/api/status")
    def status():
        return {
            "ai": "ready" if summarizer.available else "no_api_key",
            "model": summarizer.model,
            "last_refresh": store.get_meta("last_feed_refresh"),
            "categories": [
                {"slug": slug, "label": cfg["label"]} for slug, cfg in CATEGORIES.items()
            ],
            "window_years": WINDOW_YEARS,
        }

    @app.get("/api/feed")
    def feed(
        category: str | None = None,
        days: int | None = Query(default=None, ge=1, le=365),
        evidence_class: str | None = None,
    ):
        items = store.get_feed(category=category, days=days, evidence_class=evidence_class)
        last_refresh = store.get_meta("last_feed_refresh")
        return {
            "items": [
                _serialize(a, ec, cat, store, summarizer) for a, ec, cat in items
            ],
            "last_refresh": last_refresh,
            "stale": _feed_is_stale(last_refresh),
        }

    @app.post("/api/refresh")
    def refresh():
        try:
            counts = refresh_feed(pubmed, store)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"PubMed retrieval failed — feed not updated. ({exc})",
            )
        revalidation = revalidate_cached_articles(pubmed, store)
        return {
            "new": counts,
            "revalidation": revalidation,
            "last_refresh": store.get_meta("last_feed_refresh"),
        }

    @app.get("/api/search")
    def search(q: str = Query(max_length=MAX_QUERY_LENGTH), evidence_class: str | None = None):
        query = q.strip()
        if not query:
            raise HTTPException(status_code=400, detail="Search query is required.")
        now = date.today()
        try:
            result = run_search(pubmed, store, query, now=now)
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"PubMed retrieval failed — no results substituted. ({exc})",
            )
        pairs = result.articles
        if evidence_class:
            pairs = [(a, ec) for a, ec in pairs if ec == evidence_class]
        return {
            "query": query,
            "count": len(pairs),
            "from_cache": result.from_cache,
            "window_years": WINDOW_YEARS,
            "window_start": (now - timedelta(days=365 * WINDOW_YEARS)).isoformat(),
            "window_end": now.isoformat(),
            "items": [_serialize(a, ec, None, store, summarizer) for a, ec in pairs],
        }

    @app.get("/api/protocol")
    def protocol(q: str = Query(max_length=MAX_QUERY_LENGTH)):
        """Evidence-based treatment methods and exercises for a pathology.

        Built from the same validated records `/api/search` returns — this
        endpoint adds no new source of evidence, it only reads what those
        studies reported. Every displayed value has passed the deterministic
        grounding check in `protocols.grounding`."""
        query = q.strip()
        if not query:
            raise HTTPException(status_code=400, detail="Search query is required.")
        if extractor is None:
            return {
                "query": query, "status": "no_api_key",
                "studies_considered": 0, "methods": [],
            }
        try:
            result = run_search(pubmed, store, query, now=date.today())
        except Exception as exc:
            raise HTTPException(
                status_code=502,
                detail=f"PubMed retrieval failed — no results substituted. ({exc})",
            )
        return build_panel(store, extractor, figure_source, result.articles, query)

    @app.get("/api/protocol/figure")
    def protocol_figure(
        q: str = Query(max_length=MAX_QUERY_LENGTH),
        method: str = Query(max_length=MAX_QUERY_LENGTH),
    ):
        """One treatment method's source figure, on its own request.

        Open-i is the least reliable dependency here — a single lookup was
        measured taking 79.8s before failing — so a picture must never delay
        or break the evidence panel it belongs to."""
        query = q.strip()
        if not query or not method.strip():
            raise HTTPException(status_code=400, detail="Query and method are required.")
        if extractor is None or figure_source is None:
            return {"figure": None}
        try:
            result = run_search(pubmed, store, query, now=date.today())
        except Exception:
            return {"figure": None}
        return {
            "figure": figure_for_method(
                store, extractor, figure_source, result.articles, query, method.strip()
            )
        }

    @app.get("/api/article/{pmid}")
    def article_detail(pmid: str):
        record = store.get_article(pmid)
        if record is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        article, evidence_class = record
        payload = _serialize(article, evidence_class, None, store, summarizer)
        payload["abstract"] = article.abstract
        payload["mesh_terms"] = article.mesh_terms
        return payload

    @app.get("/api/article/{pmid}/summary")
    def article_summary(pmid: str):
        record = store.get_article(pmid)
        if record is None:
            raise HTTPException(status_code=404, detail="Article not found.")
        article, evidence_class = record
        return summarizer.summarize(article, evidence_class)

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    return app
