"""Inspect and process Memory V2 without starting the terminal UI."""

import argparse
import json
from pathlib import Path

from cortexterm.config import CORTEXTERM_DIR, load_runtime_config, load_effective_settings
from .model import MemoryModel
from .service import MemoryService
from .retrieval import parse_time_range
from .embeddings import LocalEmbedder, download_model


def main():
    parser = argparse.ArgumentParser(description="CortexTerm scoped memory diagnostics")
    parser.add_argument("--project", type=Path, default=Path.cwd())
    parser.add_argument("--db", type=Path, default=CORTEXTERM_DIR / "memory-v2" / "memory.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status", help="Show local queue and visible record counts; no model calls")
    commands.add_parser("setup-semantic", help="Download the local multilingual E5 embedding model (explicit network access)")
    commands.add_parser("index", help="Build/reuse local vectors for visible memories and history")
    search = commands.add_parser("search", help="Search topics with BM25 + local semantic retrieval, or browse chronological history")
    search.add_argument("query", nargs="?", default="")
    search.add_argument("--start-time", help="Inclusive ISO 8601 recording time with timezone; requires --end-time")
    search.add_argument("--end-time", help="Exclusive ISO 8601 recording time with timezone; requires --start-time")
    search.add_argument("--cursor", help="next_cursor from a time-only history page; repeat the same bounds")
    search.add_argument("--limit", type=int, default=5)
    read = commands.add_parser("read", help="Read a scoped memory or complete source turn")
    read.add_argument("id")
    process = commands.add_parser("process", help="Explicitly run queued extraction with real model calls")
    process.add_argument("--max-calls", type=int, default=5)
    process.add_argument("--retry-failed", action="store_true")
    args = parser.parse_args()
    if args.command == "setup-semantic":
        print(json.dumps({"model": download_model(CORTEXTERM_DIR / "models")}))
        return
    if args.command == "search":
        try:
            window = parse_time_range(args.start_time, args.end_time)
            if not args.query.strip() and window is None:
                raise ValueError("Provide a nonempty query or both --start-time and --end-time")
            if args.cursor is not None and args.query.strip():
                raise ValueError("--cursor requires an empty query")
            if not 1 <= args.limit <= 100:
                raise ValueError("--limit must be between 1 and 100")
        except ValueError as error:
            parser.error(str(error))
    settings = load_effective_settings(args.project).get("memory", {})
    settings = settings if isinstance(settings, dict) else {}
    service = MemoryService(args.project, args.db, embedder=LocalEmbedder(CORTEXTERM_DIR / "models"),
                            semantic_min_similarity=float(settings.get("semanticMinSimilarity", 0.8)))
    if args.command == "status":
        result = service.store.stats(service.project, service.workspace)
    elif args.command == "search":
        result = service.search(args.query,
                                start_time=args.start_time, end_time=args.end_time,
                                cursor=args.cursor, limit=args.limit)
    elif args.command == "read":
        result = service.read(args.id)
    elif args.command == "index":
        result = service.index_vectors()
    else:
        if not 1 <= args.max_calls <= 100:
            parser.error("--max-calls must be between 1 and 100")
        service.model = MemoryModel(load_runtime_config(args.project), max_calls=args.max_calls)
        if args.retry_failed:
            service.store.retry_failed(service.project, service.workspace)
        for _ in range(args.max_calls):
            if not service.process_one():
                break
        result = {"status": service.store.stats(service.project, service.workspace),
                  "model_calls": service.model.calls}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
