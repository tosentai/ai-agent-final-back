from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from draft_coach.api import create_app


def test_next_pick_then_ban_end_to_end(settings, draft_payload, demo_store):
    with TestClient(create_app(settings)) as client:
        assert client.get("/docs").status_code == 200
        assert client.get("/openapi.json").status_code == 200
        heroes = client.get("/heroes").json()
        assert {13, 17, 25, 39} <= {hero["id"] for hero in heroes}
        dataset = client.get("/dataset").json()
        assert dataset["demo"] is True
        assert dataset["unique_match_count"] == 28
        response = client.post("/draft/recommendations", json=draft_payload)
        assert response.status_code == 200
        before = response.json()
        assert before["ranking_mode"] == "draft_score"
        assert before["dataset"] == dataset
        assert [hero["hero_id"] for hero in before["recommendations"]] == [13, 25, 17]
        assert all(hero["explanation_source"] == "template" for hero in before["recommendations"])
        draft_payload["bans"].append(before["recommendations"][0]["hero_id"])
        after = client.post("/draft/recommendations", json=draft_payload).json()
        assert [hero["hero_id"] for hero in after["recommendations"]] == [25, 17]


@pytest.mark.parametrize("change", [
    {"position": 0}, {"position": 6}, {"position": True}, {"position": 1.0},
    {"position": "2"}, {"hero_pool": []}, {"hero_pool": [13, 13]},
    {"hero_pool": [999]}, {"ally_picks": [999]}, {"enemy_picks": [999]}, {"bans": [999]},
    {"ally_picks": [1, 2, 3, 4, 5, 8]}, {"enemy_picks": [1, 3, 4, 6, 7, 8]},
    {"ally_picks": [2, 2]}, {"enemy_picks": [6, 6]}, {"bans": [39, 39]},
    {"ally_picks": [26]}, {"bans": [5]}, {"bans": [6]}, {"extra": True},
])
def test_invalid_drafts(client, draft_payload, change):
    response = client.post("/draft/recommendations", json={**draft_payload, **change})
    assert response.status_code == 422
    assert response.json()["detail"]


def test_pool_overlap_excludes_picks_and_bans(client, draft_payload):
    response = client.post("/draft/recommendations", json={
        **draft_payload, "hero_pool": [2, 6, 13, 39],
    })
    assert response.status_code == 200
    assert [hero["hero_id"] for hero in response.json()["recommendations"]] == [13]


def test_no_candidates(client, draft_payload):
    response = client.post("/draft/recommendations", json={
        **draft_payload, "hero_pool": [2, 6, 39],
    })
    assert response.status_code == 200
    assert response.json() == {
        "status": "no_candidates",
        "ranking_mode": "none",
        "dataset": client.get("/dataset").json(),
        "recommendations": [],
    }


def test_missing_dataset(settings, draft_payload):
    with TestClient(create_app(settings)) as client:
        assert client.get("/heroes").json() == []
        response = client.get("/dataset")
        assert response.status_code == 200
        assert response.json() is None
        response = client.post("/draft/recommendations", json=draft_payload)
        assert response.status_code == 503
        assert response.json() == {"detail": {
            "code": "dataset_unavailable", "message": "No statistics dataset has been imported.",
        }}


def test_baseline_and_missing_stats(client, draft_payload):
    result = client.post("/draft/recommendations", json={
        **draft_payload, "hero_pool": [13, 17, 44], "ally_picks": [], "enemy_picks": [], "bans": [],
    }).json()
    assert result["ranking_mode"] == "baseline"
    assert [hero["hero_id"] for hero in result["recommendations"]] == [17, 13, 44]
    assert all(hero["score"] is None and hero["evidence"] == [] for hero in result["recommendations"])
    assert result["recommendations"][-1]["baseline_win_rate"] is None
    assert result["recommendations"][-1]["baseline_matches"] == 0


def test_cors_preflight(client):
    headers = {
        "Origin": "http://localhost:5173",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "Content-Type",
    }
    response = client.options("/draft/recommendations", headers=headers)
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == headers["Origin"]
    response = client.options("/draft/recommendations", headers={**headers, "Origin": "https://other.test"})
    assert response.status_code == 400


def test_app_instances_use_their_own_dataset(settings, demo_store, draft_payload):
    empty_settings = replace(settings, database_path=settings.database_path.with_name("empty.sqlite3"))

    with TestClient(create_app(settings)) as populated, TestClient(create_app(empty_settings)) as empty:
        assert populated.get("/dataset").json()["unique_match_count"] == 28
        assert empty.get("/dataset").json() is None
        assert populated.post("/draft/recommendations", json=draft_payload).status_code == 200
        assert empty.post("/draft/recommendations", json=draft_payload).status_code == 503
