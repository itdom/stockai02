"""Run the X ingestion pipeline explicitly with Blipbird."""

from __future__ import annotations

from typing import Sequence

from common.logger import configure_logging
from data.providers.blipbird_provider import BlipbirdProvider
from data.tasks.ingest_x_posts import build_parser, build_repository, run


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    parser.description = (
        "Search X using BLIPBIRD_API_KEY. Even in memory mode each page can incur a charge, "
        "including empty results. Start without --cursor. --limit only caps saved rows."
    )
    parser.add_argument("--max-pages", type=int, default=1, help="Maximum search requests (default 1)")
    args = parser.parse_args(argv)
    if args.cursor:
        parser.error("Start without --cursor when switching providers")
    if args.max_pages < 1:
        parser.error("--max-pages must be positive")
    provider = BlipbirdProvider(max_pages=args.max_pages)
    run(
        provider,
        build_repository(args),
        query=args.query,
        start_time=args.start_time,
        end_time=args.end_time,
        query_type=args.query_type,
        limit=args.limit,
        sleep=args.sleep,
    )
    return 0


if __name__ == "__main__":
    configure_logging()
    raise SystemExit(main())
