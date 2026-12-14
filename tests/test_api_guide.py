import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from draft_coach.api import create_app
from draft_coach.services.explanations import Explainer
from test_explanations import provider_client, provider_response

GUIDE = Path(__file__).resolve().parents[1] / "docs" / "API.md"
RECOMMENDATIONS = "/draft/recommendations"


@pytest.fixture
def examples():
    sections = re.split(r"^### (.+)$", GUIDE.read_text(encoding="utf-8"), flags=re.MULTILINE)
    pairs = zip(sections[1::2], sections[2::2])
    return {
        title: json.loads(match.group(1))
        for title, body in pairs
        if (match := re.search(r"~~~json\n(.*?)\n~~~", body, flags=re.DOTALL))
    }


def assert_response(response, status, example):
    assert response.status_code == status
    actual = response.json()
    if isinstance(example, dict):
        # The publication time is generated when loading the fixture.
        expected_dataset = example.get("dataset", example)
        actual_dataset = actual.get("dataset", actual)
        if "imported_at" in expected_dataset:
            assert actual_dataset["imported_at"].endswith("Z")
            expected_dataset["imported_at"] = actual_dataset["imported_at"]
    assert actual == example


def test_api_guide_matches_demo_and_provider_paths(examples, client, settings):
    assert_response(client.get("/heroes"), 200, examples["Demo hero catalog"])
    assert_response(client.get("/dataset"), 200, examples["Demo dataset"])
    for failure, label in [
        ("valid", "Draft ranking with generated explanations"),
        ("rate_limit", "Template fallback"),
    ]:
        with provider_client(lambda req: provider_response(req, failure)) as provider, TestClient(
            create_app(settings, explainer=Explainer("test-key", "openrouter/free", client=provider))
        ) as with_provider:
            response = with_provider.post(RECOMMENDATIONS, json=examples["Demo request"])
            assert_response(response, 200, examples[label])

    for request, result in [
        ("Baseline request", "Baseline ranking"),
        ("Unavailable pool request", "No candidates"),
    ]:
        assert_response(client.post(RECOMMENDATIONS, json=examples[request]), 200, examples[result])

    for field, value, result in [("position", 6, "Invalid position"), ("hero_pool", [999], "Unknown hero")]:
        response = client.post(RECOMMENDATIONS, json={**examples["Demo request"], field: value})
        assert_response(response, 422, examples[result])


def test_api_guide_matches_empty_database(examples, settings):
    with TestClient(create_app(settings)) as client:
        assert_response(client.get("/dataset"), 200, examples["Dataset before import"])
        response = client.post(RECOMMENDATIONS, json=examples["Demo request"])
        assert_response(response, 503, examples["Missing dataset"])


def test_json_examples_match_openapi_field_names_and_nullability(examples, client):
    openapi = client.get("/openapi.json").json()
    schemas = openapi["components"]["schemas"]
    draft = examples["Demo request"]
    result = examples["Baseline ranking"]
    last_hero = result["recommendations"][-1]

    for model, example in [
        ("Draft", draft),
        ("Hero", examples["Demo hero catalog"][0]),
        ("Dataset", result["dataset"]),
        ("DraftResult", result),
        ("Recommendation", last_hero),
        ("Evidence", examples["Template fallback"]["recommendations"][0]["evidence"][0]),
        ("DatasetError", examples["Missing dataset"]),
    ]:
        schema = schemas[model]
        assert set(schema["properties"]) == set(schema["required"]) == set(example)
        for name, value in example.items():
            if value is None:
                assert {"type": "null"} in schema["properties"][name]["anyOf"]

    routes = openapi["paths"]
    responses = routes[RECOMMENDATIONS]["post"]["responses"]
    assert set(responses) == {"200", "422", "503"}
    dataset_type = routes["/dataset"]["get"]["responses"]["200"]["content"]["application/json"]["schema"]
    assert {"type": "null"} in dataset_type["anyOf"]
