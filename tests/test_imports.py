import sqlite3
from datetime import datetime, timezone

import httpx
import pytest

from draft_coach.data.imports import ANONYMOUS_PAGE_DELAY_SECONDS, import_public, parse_match
from draft_coach.models import Draft
from draft_coach.models.match import Match
from draft_coach.models.statistics import Counts

START = datetime(2025, 1, 1, tzinfo=timezone.utc)
END = datetime(2025, 1, 2, tzinfo=timezone.utc)
ROW = {
    "match_id": 100,
    "start_time": int(START.timestamp()),
    "duration": 1800,
    "radiant_win": True,
    "radiant_team": [1, 2, 3, 4, 5],
    "dire_team": [6, 7, 8, 9, 10],
}


def test_paged_import_counts_direction_and_is_repeatable(demo_store, monkeypatch):
    cursors = []
    delays = []
    monkeypatch.setattr("draft_coach.data.imports.sleep", delays.append)

    def respond(request):
        cursor = request.url.params.get("less_than_match_id")
        cursors.append(cursor)
        if cursor is None:
            return httpx.Response(200, json=[ROW, {**ROW, "match_id": 99, "duration": 0}])
        return httpx.Response(200, json=[
            ROW,
            {**ROW, "match_id": 98, "radiant_win": False, "dire_team": [7, 8, 9, 10, 11]},
            {**ROW, "match_id": 97, "start_time": int(END.timestamp())},
        ])

    draft = Draft(position=1, hero_pool=[1, 6], ally_picks=[2, 7], enemy_picks=[3, 8], bans=[])
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        first = import_public(demo_store, client, START, END, 2)
        first_snapshot = demo_store.snapshot(draft)
        second = import_public(demo_store, client, START, END, 2)
        second_snapshot = demo_store.snapshot(draft)
    assert cursors == [None, "99", None, "99"]
    assert delays == [ANONYMOUS_PAGE_DELAY_SECONDS] * 2
    assert first.unique_match_count == second.unique_match_count == 2
    assert not first.demo
    assert first_snapshot.version == second_snapshot.version
    stats = second_snapshot.stats
    assert stats.baselines == {1: Counts(2, 1), 6: Counts(1, 0)}
    assert stats.pairs[("synergy", 1, 2)] == Counts(2, 1)
    assert stats.pairs[("synergy", 6, 7)] == Counts(1, 0)
    assert stats.pairs[("matchup", 1, 8)] == Counts(2, 1)
    assert stats.pairs[("matchup", 6, 3)] == Counts(1, 0)
    reverse = demo_store.snapshot(draft.model_copy(update={
        "hero_pool": [8], "ally_picks": [], "enemy_picks": [1],
    }))
    assert reverse.stats.pairs[("matchup", 8, 1)] == Counts(2, 1)


@pytest.mark.parametrize("change", [
    {"radiant_team": [1, 2]}, {"dire_team": [6, 7, 8, 9, 1]},
    {"radiant_team": [1, 1, 2, 3, 4]}, {"dire_team": [6, 7, 8, 9, 99]},
    {"radiant_win": None}, {"radiant_win": 1}, {"duration": 0},
    {"start_time": "1735689600"}, {"match_id": None},
])
def test_rejects_incomplete_or_invalid_lineup(change):
    assert parse_match({**ROW, **change}, set(range(1, 12))) is None


def test_failed_later_page_preserves_previous_dataset(demo_store, monkeypatch):
    delays = []
    monkeypatch.setattr("draft_coach.data.imports.sleep", delays.append)

    def respond(request):
        if "less_than_match_id" not in request.url.params:
            return httpx.Response(200, json=[ROW])
        return httpx.Response(429, headers={"Retry-After": "2"})

    previous = demo_store.dataset()
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            import_public(demo_store, client, START, END, 2)
    assert demo_store.dataset() == previous
    assert delays == [ANONYMOUS_PAGE_DELAY_SECONDS, 2, 2]


def test_timeout_retries_then_succeeds(demo_store, monkeypatch):
    delays = []
    monkeypatch.setattr("draft_coach.data.imports.sleep", delays.append)

    def respond(request):
        if not delays:
            raise httpx.ReadTimeout("Timed out", request=request)
        return httpx.Response(200, json=[ROW])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert import_public(demo_store, client, START, END, 1).unique_match_count == 1
    assert delays == [1]


def test_failed_write_rolls_back_dataset_and_statistics(demo_store, draft_payload):
    draft = Draft.model_validate(draft_payload)
    previous = demo_store.snapshot(draft)
    unknown_hero = Match(1, ROW["start_time"], True, (1, 2, 3, 4, 9999), (6, 7, 8, 9, 10))
    with pytest.raises(sqlite3.IntegrityError):
        demo_store.publish([unknown_hero], "opendota", START, END)
    assert demo_store.snapshot(draft) == previous


def test_optional_open_dota_key_is_sent_as_a_header(demo_store):
    def respond(request):
        assert request.url.host == "api.opendota.com"
        assert request.headers["Authorization"] == "Bearer fixture-key"
        assert "api_key" not in request.url.params
        return httpx.Response(200, json=[ROW])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = import_public(demo_store, client, START, END, 1, api_key="fixture-key")
        assert result.source == "opendota"


def test_rate_limit_retry_honors_one_minute_retry_after(demo_store, monkeypatch):
    delays = []
    monkeypatch.setattr("draft_coach.data.imports.sleep", delays.append)

    def respond(request):
        if not delays:
            return httpx.Response(429, headers={"Retry-After": "60"})
        return httpx.Response(200, json=[ROW])

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        assert import_public(demo_store, client, START, END, 1).unique_match_count == 1
    assert delays == [60]
