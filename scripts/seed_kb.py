"""Seed / refresh the local knowledge base (knowledge_base/*.md)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import get_settings  # noqa: E402
from backend.database.session import init_db, session_scope  # noqa: E402
from backend.rag.ingest import ingest_knowledge  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force", action="store_true", help="re-chunk and re-embed even if documents are unchanged")
    args = parser.parse_args()
    settings = get_settings()
    settings.ensure_dirs()
    init_db()
    with session_scope() as session:
        stats = ingest_knowledge(session, settings=settings, force=args.force)
    print(f"knowledge base indexed: {stats}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())