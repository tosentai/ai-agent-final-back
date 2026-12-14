import argparse
import sqlite3
from datetime import datetime, timedelta, timezone

import httpx

from .config import Settings
from .data.imports import import_public, sync_catalog
from .data.storage import Store


def utc_datetime(value: str) -> datetime:
    try:
        iso_value = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(iso_value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("Use an ISO 8601 date or timestamp.") from error
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage Draft Coach data.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("sync-heroes", help="Sync the hero catalog from dotaconstants.")
    public = commands.add_parser("import-opendota", help="Import sampled public matches.")
    period = public.add_mutually_exclusive_group(required=True)
    period.add_argument("--start", type=utc_datetime, help="Inclusive UTC start.")
    period.add_argument("--days", type=int, help="Look back this many days from current UTC time.")
    public.add_argument("--end", type=utc_datetime, help="Exclusive UTC end (with --start).")
    public.add_argument(
        "--max-pages", type=int, default=100,
        help="Maximum OpenDota pages to scan (default: %(default)s).",
    )
    args = parser.parse_args()

    try:
        settings = Settings.from_env()
        store = Store(settings.database_path)
        store.initialize()
        with httpx.Client(timeout=15, follow_redirects=True) as client:
            if args.command == "sync-heroes":
                print(f"Synced {sync_catalog(store, client)} heroes.")
            else:
                start, end = args.start, args.end
                if args.days is not None:
                    if args.days < 1 or end is not None:
                        public.error("--days must be positive and used without --end.")
                    end = datetime.now(timezone.utc)
                    start = end - timedelta(days=args.days)
                elif end is None:
                    public.error("--start requires --end.")
                dataset = import_public(
                    store, client, start, end, args.max_pages, api_key=settings.opendota_key
                )
                print(dataset.model_dump_json(indent=2))
    except (ValueError, OverflowError, OSError, KeyError, TypeError, httpx.HTTPError, sqlite3.Error) as error:
        parser.exit(1, f"Data command failed: {error}\n")


if __name__ == "__main__":
    main()
