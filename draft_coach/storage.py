import hashlib
import json
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from itertools import combinations, product
from pathlib import Path
from typing import Iterable, Iterator, Optional

from .models import Dataset, DatasetSource, Draft, EvidenceType, Hero
from .ranking import Counts, Statistics

SCHEMA = """
CREATE TABLE IF NOT EXISTS heroes (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    image_url TEXT NOT NULL,
    icon_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS active_dataset (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    version TEXT NOT NULL,
    metadata TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS hero_stats (
    hero_id INTEGER PRIMARY KEY REFERENCES heroes(id),
    games INTEGER NOT NULL,
    wins INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS pair_stats (
    type TEXT NOT NULL,
    hero_id INTEGER NOT NULL REFERENCES heroes(id),
    other_hero_id INTEGER NOT NULL REFERENCES heroes(id),
    games INTEGER NOT NULL,
    wins INTEGER NOT NULL,
    PRIMARY KEY (type, hero_id, other_hero_id)
);
"""
HERO_UPSERT = """
INSERT INTO heroes (id, name, image_url, icon_url) VALUES (?, ?, ?, ?)
ON CONFLICT (id) DO UPDATE SET
    name = excluded.name, image_url = excluded.image_url, icon_url = excluded.icon_url
"""


def upsert_catalog(conn: sqlite3.Connection, heroes: list[Hero]) -> None:
    conn.executemany(HERO_UPSERT, (
        (hero.id, hero.name, hero.image_url, hero.icon_url) for hero in heroes
    ))


@dataclass(frozen=True)
class Match:
    match_id: int
    start_time: int
    radiant_win: bool
    radiant_team: tuple[int, ...]
    dire_team: tuple[int, ...]


@dataclass(frozen=True)
class Snapshot:
    dataset: Dataset
    version: str
    stats: Statistics


class UnknownHeroes(ValueError):
    def __init__(self, ids: set[int]):
        super().__init__("Unknown hero IDs.")
        self.ids = ids


def aggregate(matches: Iterable[Match]) -> Statistics:
    hero_games: Counter[int] = Counter()
    hero_wins: Counter[int] = Counter()
    pair_games: Counter[tuple[EvidenceType, int, int]] = Counter()
    pair_wins: Counter[tuple[EvidenceType, int, int]] = Counter()

    def count_pair(kind: EvidenceType, hero: int, other: int, won: bool) -> None:
        key = (kind, hero, other)
        pair_games[key] += 1
        pair_wins[key] += won

    for match in matches:
        for lineup, won in (
            (match.radiant_team, match.radiant_win),
            (match.dire_team, not match.radiant_win),
        ):
            hero_games.update(lineup)
            if won:
                hero_wins.update(lineup)
            for hero, other in combinations(lineup, 2):
                count_pair("synergy", hero, other, won)
                count_pair("synergy", other, hero, won)

        for radiant, dire in product(match.radiant_team, match.dire_team):
            count_pair("matchup", radiant, dire, match.radiant_win)
            count_pair("matchup", dire, radiant, not match.radiant_win)

    return Statistics(
        {key: Counts(games, hero_wins[key]) for key, games in hero_games.items()},
        {key: Counts(games, pair_wins[key]) for key, games in pair_games.items()},
    )


class Store:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, timeout=10)) as conn:
            conn.execute("PRAGMA foreign_keys = ON")
            conn.row_factory = sqlite3.Row
            with conn:
                yield conn

    def initialize(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as conn:
            conn.executescript(SCHEMA)

    def save_catalog(self, heroes: list[Hero]) -> None:
        with self.connection() as conn:
            upsert_catalog(conn, heroes)

    def heroes(self) -> list[Hero]:
        with self.connection() as conn:
            return [Hero.model_validate(dict(row)) for row in conn.execute(
                "SELECT id, name, image_url, icon_url FROM heroes ORDER BY id"
            )]

    def dataset(self) -> Optional[Dataset]:
        with self.connection() as conn:
            current = conn.execute("SELECT metadata FROM active_dataset").fetchone()
            return Dataset.model_validate_json(current["metadata"]) if current else None

    def snapshot(self, draft: Draft) -> Optional[Snapshot]:
        with self.connection() as conn:
            conn.execute("BEGIN")
            current = conn.execute("SELECT version, metadata FROM active_dataset").fetchone()
            if current is None:
                return None
            known = {row["id"] for row in conn.execute("SELECT id FROM heroes")}
            unavailable = set(draft.ally_picks + draft.enemy_picks + draft.bans)
            unknown = (set(draft.hero_pool) | unavailable) - known
            if unknown:
                raise UnknownHeroes(unknown)

            pool = sorted(set(draft.hero_pool) - unavailable)
            baselines = {}
            pairs = {}
            if pool:
                placeholders = ", ".join("?" for _ in pool)
                for row in conn.execute(
                    f"SELECT * FROM hero_stats WHERE hero_id IN ({placeholders})", pool
                ):
                    baselines[row["hero_id"]] = Counts(row["games"], row["wins"])
                for kind, other_ids in (("matchup", draft.enemy_picks), ("synergy", draft.ally_picks)):
                    if not other_ids:
                        continue
                    other_placeholders = ", ".join("?" for _ in other_ids)
                    for row in conn.execute(
                        f"""SELECT * FROM pair_stats WHERE type = ? AND hero_id IN ({placeholders})
                            AND other_hero_id IN ({other_placeholders})""",
                        [kind, *pool, *other_ids],
                    ):
                        pairs[(kind, row["hero_id"], row["other_hero_id"])] = Counts(
                            row["games"], row["wins"]
                        )
            return Snapshot(
                Dataset.model_validate_json(current["metadata"]),
                current["version"],
                Statistics(baselines, pairs),
            )

    def publish(
        self,
        matches: Iterable[Match],
        source: DatasetSource,
        period_start: datetime,
        period_end: datetime,
        *,
        demo_catalog: Optional[list[Hero]] = None,
    ) -> Dataset:
        unique = {}
        for match in matches:
            unique.setdefault(match.match_id, match)
        if not unique:
            raise ValueError("No valid matches were found in the requested period.")

        metadata = Dataset(
            source=source,
            period_start=period_start,
            period_end=period_end,
            unique_match_count=len(unique),
            imported_at=datetime.now(timezone.utc),
            demo=demo_catalog is not None,
        )
        stats = aggregate(unique.values())
        digest = hashlib.sha256(metadata.model_dump_json(exclude={"imported_at"}).encode())
        for match_id in sorted(unique):
            match = unique[match_id]
            digest.update(json.dumps((
                match_id, match.start_time, match.radiant_win,
                sorted(match.radiant_team), sorted(match.dire_team),
            )).encode())
        with self.connection() as conn:
            if demo_catalog is not None:
                upsert_catalog(conn, demo_catalog)
            conn.execute("DELETE FROM pair_stats")
            conn.execute("DELETE FROM hero_stats")
            conn.executemany(
                "INSERT INTO hero_stats VALUES (?, ?, ?)",
                ((hero, counts.games, counts.wins) for hero, counts in stats.baselines.items()),
            )
            conn.executemany(
                "INSERT INTO pair_stats VALUES (?, ?, ?, ?, ?)",
                ((*key, counts.games, counts.wins) for key, counts in stats.pairs.items()),
            )
            conn.execute(
                "INSERT OR REPLACE INTO active_dataset VALUES (1, ?, ?)",
                (digest.hexdigest(), metadata.model_dump_json()),
            )
        return metadata
