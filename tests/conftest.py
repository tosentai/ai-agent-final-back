import pytest
from fastapi.testclient import TestClient

from draft_coach.api import create_app
from draft_coach.config import Settings
from draft_coach.imports import load_demo
from draft_coach.storage import Store


@pytest.fixture
def settings(tmp_path):
    return Settings(tmp_path / "test.sqlite3", cors_origins=("http://localhost:5173",))


@pytest.fixture
def demo_store(settings):
    store = Store(settings.database_path)
    store.initialize()
    load_demo(store)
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
