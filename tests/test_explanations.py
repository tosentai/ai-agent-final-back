import asyncio
import json
import logging
from contextlib import contextmanager
from dataclasses import replace
from threading import Event
from time import perf_counter

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import AsyncOpenAI

from draft_coach.api import create_app
from draft_coach.services.explanations import Explainer, LLM_DEADLINE_SECONDS, NEMOTRON_NANO_OMNI


def completion_response(candidates, kind):
    items = []
    for candidate in reversed(candidates):
        evidence = candidate["evidence"]
        best = max(evidence, key=lambda item: abs(item["adjusted_delta"]))
        direction = "above" if best["adjusted_delta"] > 0 else "below"
        relationship = "against" if best["type"] == "matchup" else "with"
        items.append({
            "hero_id": candidate["hero_id"],
            "text": f"Observed win rate {relationship} {best['other_hero_name']} was {direction} baseline; the sample is limited.",
            "evidence_ids": [best["id"]],
        })
    if kind == "wrong_language":
        items[0]["text"] = "Це український текст."
    if kind == "wrong_reference":
        items[0]["evidence_ids"] = items[-1]["evidence_ids"]
    elif kind == "wrong_hero":
        items[0]["hero_id"] = 44
    elif kind == "missing_hero":
        items.pop()
    elif kind == "invalid_json":
        return "not JSON"
    return json.dumps({"explanations": items}, ensure_ascii=False)


def provider_client(handler):
    return AsyncOpenAI(
        api_key="test-key",
        base_url="https://openrouter.ai/api/v1",
        max_retries=0,
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )


@contextmanager
def app_with_provider(settings, handler, model="openrouter/free"):
    provider = provider_client(handler)
    with TestClient(create_app(settings, explainer=Explainer("", model, provider))) as client:
        try:
            yield client
        finally:
            client.portal.call(provider.close)


def provider_response(request, kind="valid"):
    if kind == "rate_limit":
        return httpx.Response(429, json={"error": {"message": "Rate limit"}})
    if kind == "provider_error":
        return httpx.Response(502, json={"error": {"message": "Provider unavailable"}})
    if kind == "timeout":
        raise httpx.ReadTimeout("Timed out", request=request)
    if kind == "disconnect":
        class DisconnectedStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b": OPENROUTER PROCESSING\n\n"
                raise httpx.ReadError("Connection closed", request=request)

        return httpx.Response(200, stream=DisconnectedStream(),
                              headers={"Content-Type": "text/event-stream"})
    if kind == "invalid_envelope":
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                              text='data: {"choices":[null]}\n\n')
    body = json.loads(request.content)
    payload = json.loads(body["messages"][1]["content"])
    assert set(payload) == {"candidates", "ranking_mode"}
    assert payload["ranking_mode"] == "draft_score"
    assert len(payload["candidates"]) == 3
    assert all(candidate["hero_name"] and all(pair["other_hero_name"] for pair in candidate["evidence"])
               for candidate in payload["candidates"])
    if body["model"] == f"{NEMOTRON_NANO_OMNI}:free":
        assert "response_format" not in body
        assert body["reasoning"] == {"enabled": False}
        assert "JSON array" in body["messages"][0]["content"]
    else:
        assert body["model"] == "openrouter/free"
        assert body["response_format"]["type"] == "json_schema"
    content = completion_response(payload["candidates"], kind)
    if body["model"] == f"{NEMOTRON_NANO_OMNI}:free" and kind == "valid":
        content = json.dumps(json.loads(content)["explanations"])
    assert body["max_tokens"] == 800
    assert body["stream"] is True
    assert body["provider"] == {"allow_fallbacks": False}
    chunks = [
        {"choices": [{"index": 0, "delta": {"content": part}, "finish_reason": None}]}
        for part in (content[:len(content) // 2], content[len(content) // 2:])
    ]
    chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
    events = "".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks)
    return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                          text=events + "data: [DONE]\n\n")



def scoring_fields(result):
    return {
        **result,
        "recommendations": [
            {key: value for key, value in hero.items() if key not in ("explanation", "explanation_source")}
            for hero in result["recommendations"]
        ],
    }


def test_verified_explanations_leave_ranking_untouched_and_cache_normalized_draft(
    client, settings, draft_payload, monkeypatch,
):
    baseline = client.post("/draft/recommendations", json=draft_payload).json()
    calls = []

    def respond(request):
        calls.append(request.url)
        return provider_response(request)

    def openrouter_sdk(**options):
        assert options == {
            "api_key": "test-key",
            "base_url": "https://openrouter.ai/api/v1",
            "timeout": 8.0,
            "max_retries": 0,
        }
        return provider_client(respond)

    monkeypatch.setattr("draft_coach.services.explanations.AsyncOpenAI", openrouter_sdk)
    with TestClient(create_app(replace(settings, openrouter_key="test-key"))) as with_key:
        result = with_key.post("/draft/recommendations", json=draft_payload).json()
        reordered = {key: list(reversed(value)) if isinstance(value, list) else value
                     for key, value in draft_payload.items()}
        assert with_key.post("/draft/recommendations", json=reordered).json() == result
        assert calls == [httpx.URL("https://openrouter.ai/api/v1/chat/completions")]
        assert all(hero["explanation_source"] == "llm" for hero in result["recommendations"])
        assert scoring_fields(result) == scoring_fields(baseline)


@pytest.mark.parametrize("failure", [
    "rate_limit", "provider_error", "timeout", "wrong_reference", "wrong_hero", "missing_hero", "invalid_json",
    "invalid_envelope", "disconnect", "wrong_language",
])
def test_provider_failure_falls_back_without_caching_failure(
    client, settings, draft_payload, failure,
):
    outcomes = iter([failure, "valid"])

    def respond(request):
        return provider_response(request, next(outcomes))

    with app_with_provider(settings, respond) as with_key:
        fallback = with_key.post("/draft/recommendations", json=draft_payload).json()
        assert fallback == client.post("/draft/recommendations", json=draft_payload).json()
        retried = with_key.post("/draft/recommendations", json=draft_payload).json()
        assert all(hero["explanation_source"] == "llm" for hero in retried["recommendations"])


def test_insufficient_evidence_skips_provider(settings, draft_payload, demo_store):
    def respond(request):
        pytest.fail("The provider must be skipped for baseline rankings.")

    with app_with_provider(settings, respond) as with_key:
        response = with_key.post("/draft/recommendations", json={
            **draft_payload, "ally_picks": [], "enemy_picks": [],
        })
        assert response.status_code == 200
        assert all(hero["explanation_source"] == "template"
                   for hero in response.json()["recommendations"])


def test_deadline_cancels_keepalive_stream_and_returns_template(client, settings, draft_payload, caplog):
    closed = Event()
    calls = []

    class KeepaliveStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            for _ in range(100):
                yield b": OPENROUTER PROCESSING\n\n"
                await asyncio.sleep(0.1)
            pytest.fail("The client should cancel before the provider finishes.")

        async def aclose(self):
            closed.set()

    def respond(request):
        calls.append(request.url)
        if len(calls) == 1:
            return httpx.Response(200, stream=KeepaliveStream(),
                                  headers={"Content-Type": "text/event-stream"})
        return provider_response(request)

    caplog.set_level(logging.INFO, logger="uvicorn.error.creepstat")
    baseline = client.post("/draft/recommendations", json=draft_payload).json()
    with app_with_provider(settings, respond) as with_key:
        started = perf_counter()
        fallback = with_key.post("/draft/recommendations", json=draft_payload)
        elapsed = perf_counter() - started
        assert fallback.status_code == 200
        assert fallback.json() == baseline
        assert LLM_DEADLINE_SECONDS - 0.1 <= elapsed < LLM_DEADLINE_SECONDS + 0.75
        assert closed.is_set()
        assert len(calls) == 1
        assert "reason=timeout explanation_source=template" in caplog.text
        assert "draft_ranking duration_ms=" in caplog.text

        response = with_key.post("/draft/recommendations", json=draft_payload)
        assert all(hero["explanation_source"] == "llm" for hero in response.json()["recommendations"])
        assert len(calls) == 2


def test_deadline_cancels_provider_routing(client, settings, draft_payload, monkeypatch):
    monkeypatch.setattr("draft_coach.services.explanations.LLM_DEADLINE_SECONDS", 0.05)
    cancelled = Event()

    async def respond(_request):
        try:
            await asyncio.sleep(10)
        finally:
            cancelled.set()

    baseline = client.post("/draft/recommendations", json=draft_payload).json()
    with app_with_provider(settings, respond) as with_key:
        started = perf_counter()
        assert with_key.post("/draft/recommendations", json=draft_payload).json() == baseline
        assert perf_counter() - started < 0.75
        assert cancelled.is_set()


def test_template_names_and_sample_boundaries():
    from draft_coach.models.recommendation import Evidence, RankedHero
    from draft_coach.services.explanations import template

    def pair(kind, other, games, delta):
        return Evidence(id=f"{kind}:13:{other}", type=kind, other_hero_id=other,
                        games=games, wins=games // 2, raw_win_rate=0.5, adjusted_delta=delta)

    hero = RankedHero(hero_id=13, score=0.0, baseline_win_rate=0.5, baseline_matches=50,
                      evidence=[pair("matchup", 6, 29, -0.1),
                                pair("matchup", 26, 40, 0.02),
                                pair("synergy", 5, 30, 0.08)])
    names = {6: "Drow Ranger", 26: "Lion", 5: "Crystal Maiden"}
    explanation = template(hero, names)
    assert "Against Drow Ranger" in explanation
    assert "below baseline" in explanation
    assert "with Crystal Maiden" in explanation
    assert "above baseline" in explanation
    assert "limited" in explanation
    assert "Lion" not in explanation

    hero.evidence[0].games = 30
    assert "limited" not in template(hero, names)


def test_nemotron_uses_plain_json_with_reasoning_disabled(client, settings, draft_payload):
    with app_with_provider(settings, provider_response, f"{NEMOTRON_NANO_OMNI}:free") as with_key:
        response = with_key.post("/draft/recommendations", json=draft_payload)

    assert response.status_code == 200
    result = response.json()
    assert all(hero["explanation_source"] == "llm" for hero in result["recommendations"])
    assert scoring_fields(result) == scoring_fields(
        client.post("/draft/recommendations", json=draft_payload).json()
    )


@pytest.mark.parametrize(("failure", "reason"), [
    ("length", "completion_token_limit"),
    ("invalid_json", "invalid_json"),
    ("wrong_reference", "unknown_evidence_reference"),
    ("wrong_hero", "unknown_candidate"),
    ("missing_hero", "missing_candidate"),
    ("wrong_language", "non_english_explanation"),
])
def test_fallback_logs_precise_reason(settings, draft_payload, demo_store, caplog, failure, reason):
    def respond(request):
        if failure == "length":
            chunk = {"choices": [{"delta": {"reasoning": "thinking"}, "finish_reason": "length"}]}
            return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                                  text=f"data: {json.dumps(chunk)}\n\n")
        return provider_response(request, failure)

    caplog.set_level(logging.INFO, logger="uvicorn.error.creepstat")
    with app_with_provider(settings, respond) as with_key:
        response = with_key.post("/draft/recommendations", json=draft_payload)

    assert response.status_code == 200
    assert all(hero["explanation_source"] == "template" for hero in response.json()["recommendations"])
    assert f"reason={reason} explanation_source=template" in caplog.text
    assert "test-key" not in caplog.text


def test_nemotron_receives_rank_and_all_draft_evidence(settings, draft_payload, demo_store):
    seen = []

    def respond(request):
        body = json.loads(request.content)
        payload = json.loads(body["messages"][1]["content"])
        seen.extend(payload["candidates"])
        assert "3 to 4 sentences" in body["messages"][0]["content"]
        assert body["reasoning"] == {"enabled": False}
        return provider_response(request)

    with app_with_provider(settings, respond, f"{NEMOTRON_NANO_OMNI}:free") as client:
        response = client.post("/draft/recommendations", json=draft_payload)

    assert response.status_code == 200
    assert all(item["explanation_source"] == "llm" for item in response.json()["recommendations"])
    assert [candidate["rank"] for candidate in seen] == [1, 2, 3]
    assert all({pair["type"] for pair in candidate["evidence"]} == {"matchup", "synergy"}
               for candidate in seen)
