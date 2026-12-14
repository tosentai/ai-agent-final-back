import json
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient
from openai import OpenAI

from draft_coach.api import create_app
from draft_coach.services.explanations import Explainer


def completion_response(candidates, kind):
    items = []
    for candidate in reversed(candidates):
        evidence = candidate["evidence"]
        best = max(evidence, key=lambda item: abs(item["adjusted_delta"]))
        direction = "вищу" if best["adjusted_delta"] > 0 else "нижчу"
        relationship = (
            "проти одного з обраних суперників" if best["type"] == "matchup"
            else "разом з одним з обраних союзників"
        )
        items.append({
            "hero_id": candidate["hero_id"],
            "text": f"У цих матчах герой мав {direction} частку перемог {relationship}.",
            "evidence_ids": [best["id"]],
        })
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
    return OpenAI(
        api_key="test-key",
        base_url="https://openrouter.ai/api/v1",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


def provider_response(request, kind="valid"):
    if kind == "rate_limit":
        return httpx.Response(429, json={"error": {"message": "Rate limit"}})
    if kind == "timeout":
        raise httpx.ReadTimeout("Timed out", request=request)
    if kind == "invalid_envelope":
        return httpx.Response(200, json={"choices": [None]})
    body = json.loads(request.content)
    payload = json.loads(body["messages"][1]["content"])
    assert set(payload) == {"candidates", "ranking_mode"}
    assert payload["ranking_mode"] == "draft_score"
    assert len(payload["candidates"]) == 3
    assert body["model"] == "openrouter/free"
    assert body["response_format"]["type"] == "json_schema"
    content = completion_response(payload["candidates"], kind)
    return httpx.Response(200, json={
        "id": "example", "created": 1, "model": "openrouter/free", "object": "chat.completion",
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                     "finish_reason": "stop"}],
    })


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

    monkeypatch.setattr("draft_coach.services.explanations.OpenAI", openrouter_sdk)
    with TestClient(create_app(replace(settings, openrouter_key="test-key"))) as with_key:
        result = with_key.post("/draft/recommendations", json=draft_payload).json()
        reordered = {key: list(reversed(value)) if isinstance(value, list) else value
                     for key, value in draft_payload.items()}
        assert with_key.post("/draft/recommendations", json=reordered).json() == result
        assert calls == [httpx.URL("https://openrouter.ai/api/v1/chat/completions")]
        assert all(hero["explanation_source"] == "llm" for hero in result["recommendations"])
        assert scoring_fields(result) == scoring_fields(baseline)


@pytest.mark.parametrize("failure", [
    "rate_limit", "timeout", "wrong_reference", "wrong_hero", "missing_hero", "invalid_json",
    "invalid_envelope",
])
def test_provider_failure_falls_back_without_caching_failure(
    client, settings, draft_payload, failure,
):
    outcomes = iter([failure, "valid"])

    def respond(request):
        return provider_response(request, next(outcomes))

    with provider_client(respond) as provider, TestClient(
        create_app(settings, explainer=Explainer("test-key", "openrouter/free", client=provider))
    ) as with_key:
        fallback = with_key.post("/draft/recommendations", json=draft_payload).json()
        assert fallback == client.post("/draft/recommendations", json=draft_payload).json()
        retried = with_key.post("/draft/recommendations", json=draft_payload).json()
        assert all(hero["explanation_source"] == "llm" for hero in retried["recommendations"])


def test_insufficient_evidence_skips_provider(settings, draft_payload, demo_store):
    def respond(request):
        pytest.fail("The provider must be skipped for baseline rankings.")

    with provider_client(respond) as provider, TestClient(
        create_app(settings, explainer=Explainer("test-key", "openrouter/free", client=provider))
    ) as with_key:
        response = with_key.post("/draft/recommendations", json={
            **draft_payload, "ally_picks": [], "enemy_picks": [],
        })
        assert response.status_code == 200
        assert all(hero["explanation_source"] == "template"
                   for hero in response.json()["recommendations"])
