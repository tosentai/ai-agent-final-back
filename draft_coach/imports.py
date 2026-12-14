import json
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from time import sleep
from typing import Callable, Optional

import httpx

from .models import Dataset, Hero
from .storage import Match, Store

DATA_PATH = Path(__file__).with_name("data")
DOTACONSTANTS_URL = "https://raw.githubusercontent.com/odota/dotaconstants/master/build/heroes.json"
IMAGE_BASE_URL = "https://cdn.cloudflare.steamstatic.com"
PUBLIC_MATCHES_URL = "https://api.opendota.com/api/publicMatches"
MAX_REQUEST_ATTEMPTS = 3


def fetch_json(client: httpx.Client, url: str, params: Optional[dict] = None):
    for attempt in range(MAX_REQUEST_ATTEMPTS):
        delay = 2 ** attempt
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as error:
            status = error.response.status_code
            if status != 429 and not 500 <= status < 600:
                raise
            retry_after = error.response.headers.get("Retry-After", "")
            if retry_after.isdecimal():
                delay = int(retry_after)
            elif retry_after:
                try:
                    retry_at = parsedate_to_datetime(retry_after)
                    if retry_at.utcoffset() is not None:
                        delay = max(0, (retry_at - datetime.now(timezone.utc)).total_seconds())
                except (ValueError, OverflowError):
                    pass
            if attempt == MAX_REQUEST_ATTEMPTS - 1 or delay > 30:
                raise
        except httpx.TransportError:
            if attempt == MAX_REQUEST_ATTEMPTS - 1:
                raise
        sleep(delay)


def sync_catalog(store: Store, client: httpx.Client) -> int:
    rows = fetch_json(client, DOTACONSTANTS_URL)
    if not isinstance(rows, dict) or not rows:
        raise ValueError("Unexpected dotaconstants catalog format.")
    catalog = [
        Hero(
            id=row["id"],
            name=row["localized_name"],
            image_url=IMAGE_BASE_URL + row["img"].removesuffix("?"),
            icon_url=IMAGE_BASE_URL + row["icon"].removesuffix("?"),
        )
        for row in rows.values()
    ]
    store.save_catalog(catalog)
    return len(catalog)


def positive_int(value: object) -> bool:
    return type(value) is int and 0 < value <= 2**63 - 1


def parse_match(row: object, known: set[int]) -> Optional[Match]:
    if not isinstance(row, dict):
        return None
    required_integers = ("match_id", "start_time", "duration")
    if any(not positive_int(row.get(field)) for field in required_integers):
        return None
    radiant_win = row.get("radiant_win")
    if type(radiant_win) is not bool:
        return None
    radiant = row.get("radiant_team")
    dire = row.get("dire_team")
    if not isinstance(radiant, list) or not isinstance(dire, list):
        return None
    if len(radiant) != 5 or len(dire) != 5:
        return None
    lineup = radiant + dire
    if any(not positive_int(hero) or hero not in known for hero in lineup):
        return None
    if len(set(lineup)) != 10:
        return None
    return Match(row["match_id"], row["start_time"], radiant_win, tuple(radiant), tuple(dire))


def import_public(
    store: Store,
    client: httpx.Client,
    start: datetime,
    end: datetime,
    max_pages: int,
    *,
    progress: Callable[[str], None] = print,
) -> Dataset:
    if start.utcoffset() is None or end.utcoffset() is None or start >= end or max_pages < 1:
        raise ValueError("The UTC period must be increasing and max pages must be positive.")
    known = {hero.id for hero in store.heroes()}
    if not known:
        raise ValueError("Sync the hero catalog before importing public matches.")

    matches = {}
    cursor = None
    lower, upper = start.timestamp(), end.timestamp()
    for page_number in range(1, max_pages + 1):
        params = {"less_than_match_id": cursor} if cursor is not None else None
        page = fetch_json(client, PUBLIC_MATCHES_URL, params)
        if not isinstance(page, list):
            raise ValueError("Unexpected OpenDota response: expected an array.")
        if not page:
            break
        ids = [
            row["match_id"] for row in page
            if isinstance(row, dict) and positive_int(row.get("match_id"))
        ]
        if not ids or (cursor is not None and min(ids) >= cursor):
            raise ValueError("OpenDota pagination did not advance.")
        cursor = min(ids)
        for row in page:
            match = parse_match(row, known)
            if match and lower <= match.start_time < upper:
                matches.setdefault(match.match_id, match)
        progress(f"Page {page_number}: {len(matches)} unique valid matches in the period.")
    return store.publish(
        matches.values(), "opendota", start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    )


def load_demo(store: Store) -> Dataset:
    catalog = [
        Hero.model_validate(row)
        for row in json.loads((DATA_PATH / "demo_heroes.json").read_text())
    ]
    known = {hero.id for hero in catalog}
    fixture = json.loads((DATA_PATH / "demo_matches.json").read_text())
    matches = []
    for row in fixture:
        match = parse_match(row, known)
        if match is None:
            raise ValueError("The bundled demo contains an invalid match.")
        matches.append(match)
    return store.publish(
        matches,
        "synthetic_demo",
        datetime(2025, 1, 1, tzinfo=timezone.utc),
        datetime(2025, 1, 2, tzinfo=timezone.utc),
        demo_catalog=catalog,
    )
