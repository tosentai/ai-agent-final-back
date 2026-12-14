import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from draft_coach.api import create_app
from draft_coach.config import Settings
from draft_coach.data.imports import parse_match
from draft_coach.models import Hero
from draft_coach.data.storage import Store

DATA = Path(__file__).with_name("data")


@pytest.fixture
def settings(tmp_path):
    return Settings(tmp_path / "test.sqlite3", cors_origins=("http://localhost:5173",))


@pytest.fixture
def demo_store(settings):
    store = Store(settings.database_path)
    store.initialize()
    heroes = [
        Hero.model_validate(row)
        for row in json.loads((DATA / "demo_heroes.json").read_text())
    ]
    store.save_catalog(heroes)
    known = {hero.id for hero in heroes}
    matches = [
        parse_match(row, known)
        for row in json.loads((DATA / "demo_matches.json").read_text())
    ]
    assert all(match is not None for match in matches)
    store.publish(
        matches,
        "synthetic_demo",
        datetime(2025, 1, 1, tzinfo=timezone.utc),
        datetime(2025, 1, 2, tzinfo=timezone.utc),
    )
    return store


@pytest.fixture
def client(settings, demo_store):
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def draft_payload():
    return {
        "position": 2,
        "hero_pool": [13, 17, 25, 39],
        "ally_picks": [2, 5],
        "enemy_picks": [6, 26],
        "bans": [39],
    }
