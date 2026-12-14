import argparse
import sqlite3
from datetime import datetime, timezone

import httpx

from .config import Settings
from .imports import import_public, load_demo, sync_catalog
from .storage import Store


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
    commands.add_parser("load-demo", help="Load the bundled synthetic dataset offline.")
    public = commands.add_parser("import-opendota", help="Import sampled public matches.")
    public.add_argument("--start", required=True, type=utc_datetime, help="Inclusive UTC start.")
    public.add_argument("--end", required=True, type=utc_datetime, help="Exclusive UTC end.")
    public.add_argument("--max-pages", type=int, default=10)
    args = parser.parse_args()

    try:
        store = Store(Settings.from_env().database_path)
        store.initialize()
        if args.command == "load-demo":
            print(load_demo(store).model_dump_json(indent=2))
            return
        with httpx.Client(timeout=15, follow_redirects=True) as client:
            if args.command == "sync-heroes":
                print(f"Synced {sync_catalog(store, client)} heroes.")
            else:
                dataset = import_public(store, client, args.start, args.end, args.max_pages)
                print(dataset.model_dump_json(indent=2))
    except (ValueError, OSError, KeyError, TypeError, httpx.HTTPError, sqlite3.Error) as error:
        parser.exit(1, f"Data command failed: {error}\n")


if __name__ == "__main__":
    main()
