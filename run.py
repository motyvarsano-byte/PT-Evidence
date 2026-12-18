"""PT Evidence — local entry point.

    python run.py

Then open http://127.0.0.1:8017

Optional environment (or a `.env` file next to this script):
    GEMINI_API_KEY=...             enables AI clinical summaries
    PT_EVIDENCE_MODEL=...          override the summary model (default gemini-3.5-flash-lite)
    PT_EVIDENCE_EMAIL=...          contact email sent to NCBI (courtesy)
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOST = "127.0.0.1"
PORT = 8017


def load_dotenv(path: Path) -> None:
    """Tiny .env loader: KEY=VALUE lines, no quoting rules, env wins."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def build_app():
    load_dotenv(ROOT / ".env")
    # Imports happen after .env so PT_EVIDENCE_MODEL / API key are visible.
    from app.evidence.pubmed_client import PubMedClient
    from app.main import create_app
    from app.protocols.extractor import build_extractor
    from app.protocols.figures import CompositeFigureSource, OpenIFigureSource
    from app.protocols.wikimedia import WikimediaFigureSource
    from app.store import Store
    from app.summarizer import build_summarizer

    # Vercel's filesystem is read-only except /tmp.
    data_dir = Path("/tmp/pt-evidence") if os.environ.get("VERCEL") else ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    store = Store(data_dir / "pt_evidence.db")
    pubmed = PubMedClient(
        tool="pt-evidence",
        email=os.environ.get("PT_EVIDENCE_EMAIL") or None,
    )
    summarizer = build_summarizer(store)
    extractor = build_extractor(store)
    # PMC first (an academic figure, when one exists); Wikimedia Commons only
    # when PMC has nothing to show. Every Wikimedia figure is labelled as
    # such (Figure.is_academic=False) — never presented as if from a study.
    figure_source = CompositeFigureSource(
        primary=OpenIFigureSource(),
        fallback=WikimediaFigureSource(),
    )
    return create_app(
        store=store,
        pubmed=pubmed,
        summarizer=summarizer,
        extractor=extractor,
        figure_source=figure_source,
    )


app = build_app()


if __name__ == "__main__":
    import uvicorn

    print(f"\n  PT Evidence running at http://{HOST}:{PORT}\n")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")
