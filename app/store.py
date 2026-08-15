"""SQLite cache for validated evidence records (PRD §4.4).

The store is a cache, never a gate: only records that already passed the
validator are written here, and eligibility is never decided at read time.
A single connection guarded by a lock is plenty for a private single-user app.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import asdict
from datetime import date, datetime, timedelta
from pathlib import Path

from .evidence.models import Article
from .evidence.relevance import clinical_relevance, rehab_relevance_score
from .evidence.validator import EVIDENCE_RANK

_SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    pmid TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    evidence_class TEXT NOT NULL,
    pub_date TEXT NOT NULL DEFAULT '',
    fetched_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feed_items (
    category TEXT NOT NULL,
    pmid TEXT NOT NULL,
    first_seen_at TEXT NOT NULL,
    PRIMARY KEY (category, pmid)
);
CREATE TABLE IF NOT EXISTS summaries (
    pmid TEXT PRIMARY KEY,
    cache_key TEXT NOT NULL,
    model TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS protocols (
    pmid TEXT PRIMARY KEY,
    cache_key TEXT NOT NULL,
    model TEXT NOT NULL,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS figures (
    cache_key TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS search_cache (
    query_key TEXT PRIMARY KEY,
    pmids TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path):
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    # ------------------------------------------------------------- articles

    def upsert_articles(
        self, records: list[tuple[Article, str]], now: datetime | None = None
    ) -> None:
        ts = (now or datetime.now()).isoformat(timespec="seconds")
        rows = [
            (a.pmid, json.dumps(asdict(a)), evidence_class, a.pub_date, ts)
            for a, evidence_class in records
        ]
        with self._lock:
            self._conn.executemany(
                "INSERT OR REPLACE INTO articles"
                " (pmid, data, evidence_class, pub_date, fetched_at)"
                " VALUES (?, ?, ?, ?, ?)",
                rows,
            )
            self._conn.commit()

    def get_article(self, pmid: str) -> tuple[Article, str] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data, evidence_class FROM articles WHERE pmid = ?", (pmid,)
            ).fetchone()
        if row is None:
            return None
        return Article(**json.loads(row[0])), row[1]

    def get_articles(self, pmids: list[str]) -> list[tuple[Article, str]]:
        results = []
        for pmid in pmids:
            record = self.get_article(pmid)
            if record is not None:
                results.append(record)
        return results

    def get_stale_article_pmids(self, older_than: datetime, limit: int) -> list[str]:
        """PMIDs whose cached data was last written before `older_than`,
        oldest first (Rule F periodic re-validation candidates)."""
        cutoff = older_than.isoformat(timespec="seconds")
        with self._lock:
            rows = self._conn.execute(
                "SELECT pmid FROM articles WHERE fetched_at < ?"
                " ORDER BY fetched_at ASC LIMIT ?",
                (cutoff, limit),
            ).fetchall()
        return [r[0] for r in rows]

    def remove_articles(self, pmids: list[str]) -> None:
        """Purge a record and everything keyed on it (Rule F: a record that
        re-validation finds ineligible, e.g. now-retracted, must not be
        displayed)."""
        if not pmids:
            return
        placeholders = ",".join("?" * len(pmids))
        with self._lock:
            self._conn.execute(
                f"DELETE FROM articles WHERE pmid IN ({placeholders})", pmids
            )
            self._conn.execute(
                f"DELETE FROM feed_items WHERE pmid IN ({placeholders})", pmids
            )
            self._conn.execute(
                f"DELETE FROM summaries WHERE pmid IN ({placeholders})", pmids
            )
            # A study Rule F has just disqualified must not survive as a
            # treatment row either — the panel makes stronger-sounding
            # claims than the card it came from.
            self._conn.execute(
                f"DELETE FROM protocols WHERE pmid IN ({placeholders})", pmids
            )
            self._conn.commit()

    # ------------------------------------------------------------- feed

    def add_feed_items(self, category: str, pmids: list[str]) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        new = 0
        with self._lock:
            for pmid in pmids:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO feed_items (category, pmid, first_seen_at)"
                    " VALUES (?, ?, ?)",
                    (category, pmid, now),
                )
                new += cur.rowcount
            self._conn.commit()
        return new

    def get_feed(
        self,
        category: str | None = None,
        days: int | None = None,
        evidence_class: str | None = None,
        now: date | None = None,
    ) -> list[tuple[Article, str, str]]:
        sql = (
            "SELECT a.data, a.evidence_class, f.category FROM feed_items f"
            " JOIN articles a ON a.pmid = f.pmid WHERE 1=1"
        )
        params: list = []
        if category:
            sql += " AND f.category = ?"
            params.append(category)
        if evidence_class:
            sql += " AND a.evidence_class = ?"
            params.append(evidence_class)
        if days is not None:
            cutoff = ((now or date.today()) - timedelta(days=days)).isoformat()
            sql += " AND a.pub_date != '' AND a.pub_date >= ?"
            params.append(cutoff)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        items = [(Article(**json.loads(d)), ec, cat) for d, ec, cat in rows]
        # PRD ranking order (§3.1): clinical relevance, evidence hierarchy,
        # recency, rehab relevance. Stable sorts, lowest priority first.
        items.sort(key=lambda t: -rehab_relevance_score(t[0]))
        items.sort(key=lambda t: t[0].pub_date, reverse=True)
        items.sort(key=lambda t: EVIDENCE_RANK.get(t[1], 99))
        items.sort(key=lambda t: -clinical_relevance(t[0]))
        return items

    # ------------------------------------------------------------- summaries

    def save_summary(self, pmid: str, cache_key: str, model: str, data: dict) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO summaries (pmid, cache_key, model, data, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (pmid, cache_key, model, json.dumps(data), now),
            )
            self._conn.commit()

    def get_summary(self, pmid: str, cache_key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM summaries WHERE pmid = ? AND cache_key = ?",
                (pmid, cache_key),
            ).fetchone()
        return json.loads(row[0]) if row else None

    # ------------------------------------------------------------- protocols

    def save_protocol(self, pmid: str, cache_key: str, model: str, data: list) -> None:
        """Cache the *verified* treatment records for one study, so the
        grounding check is paid for once per (abstract, prompt, model)."""
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO protocols (pmid, cache_key, model, data, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (pmid, cache_key, model, json.dumps(data), now),
            )
            self._conn.commit()

    def get_protocol(self, pmid: str, cache_key: str) -> list | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM protocols WHERE pmid = ? AND cache_key = ?",
                (pmid, cache_key),
            ).fetchone()
        return json.loads(row[0]) if row else None

    # ------------------------------------------------------------- figures

    def save_figure(self, cache_key: str, data: dict | None) -> None:
        """A `None` result is cached too: "no qualifying figure exists for
        this method" is an answer, and re-asking Open-i on every page load
        would be both slow and rude to NLM."""
        now = datetime.now().isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO figures (cache_key, data, created_at)"
                " VALUES (?, ?, ?)",
                (cache_key, json.dumps(data), now),
            )
            self._conn.commit()

    def get_figure(
        self, cache_key: str, max_age_hours: float = 24 * 30, now: datetime | None = None
    ) -> tuple[dict | None] | None:
        """Returns `None` when nothing is cached, or a 1-tuple wrapping the
        cached value (which may itself be `None`)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT data, created_at FROM figures WHERE cache_key = ?", (cache_key,)
            ).fetchone()
        if row is None:
            return None
        created = datetime.fromisoformat(row[1])
        if (now or datetime.now()) - created > timedelta(hours=max_age_hours):
            return None
        return (json.loads(row[0]),)

    # ------------------------------------------------------------- search cache

    def save_search(self, query_key: str, pmids: list[str], now: datetime | None = None) -> None:
        created = (now or datetime.now()).isoformat(timespec="seconds")
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO search_cache (query_key, pmids, created_at)"
                " VALUES (?, ?, ?)",
                (query_key, json.dumps(pmids), created),
            )
            self._conn.commit()

    def get_search(
        self, query_key: str, max_age_hours: float, now: datetime | None = None
    ) -> list[str] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT pmids, created_at FROM search_cache WHERE query_key = ?",
                (query_key,),
            ).fetchone()
        if row is None:
            return None
        created = datetime.fromisoformat(row[1])
        if (now or datetime.now()) - created > timedelta(hours=max_age_hours):
            return None
        return json.loads(row[0])

    # ------------------------------------------------------------- meta

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value)
            )
            self._conn.commit()

    def get_meta(self, key: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = ?", (key,)
            ).fetchone()
        return row[0] if row else None
