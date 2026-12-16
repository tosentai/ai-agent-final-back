# CreepStat Draft Coach API

## Local setup

From the repository root, with Python 3.9 or later:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp -n .env.example .env
python -m draft_coach.cli sync-heroes
python -m draft_coach.cli import-opendota --days 7
python -m uvicorn draft_coach.api:app --reload
```

Use `http://127.0.0.1:8000` as the API base URL. The [Swagger UI](http://127.0.0.1:8000/docs) and [OpenAPI schema](http://127.0.0.1:8000/openapi.json) are served by the same process.

Set `CORS_ORIGINS` in `.env` to the comma-separated frontend origins, including scheme and port and omitting trailing slashes. The example allows `http://localhost:5173` and `http://127.0.0.1:5173`.

Set `OPENROUTER_API_KEY` in the backend's `.env` to enable generated explanations. Create a key in [OpenRouter](https://openrouter.ai/settings/keys). Set `OPENDOTA_API_KEY` if you have an [OpenDota key](https://www.opendota.com/api-keys). Public data import also works without one. The browser sends neither provider key. Restart the API after changing environment values. A blank OpenRouter key enables deterministic English template explanations.

In Swagger UI, run `GET /dataset` to confirm `source: "opendota"` and `demo: false`. Then open `POST /draft/recommendations`, select **Try it out**, and execute the **Mid hero pool into Luna** example. Statistics and ordering depend on the most recent import. Generated explanations are requested when every recommended hero has pair evidence.

## Endpoints

| Method | Path | Purpose | Status codes |
| --- | --- | --- | --- |
| GET | `/heroes` | Load the hero catalog, ordered by ID | 200 |
| GET | `/dataset` | Load the active statistics dataset metadata | 200 |
| POST | `/draft/recommendations` | Rank up to three heroes from a player's pool | 200, 422, 503 |
| GET | `/docs` | Interactive Swagger UI | 200 |
| GET | `/openapi.json` | Machine-readable API contract | 200 |

### Hero catalog

`GET /heroes` returns a JSON array of hero objects. A fresh database returns `[]`.

| Field | Type | Required | Nullable | Meaning |
| --- | --- | --- | --- | --- |
| `id` | integer | yes | no | Positive dotaconstants hero ID used throughout the API |
| `name` | string | yes | no | Localized English display name from dotaconstants |
| `image_url` | string | yes | no | Absolute HTTPS portrait URL |
| `icon_url` | string | yes | no | Absolute HTTPS icon URL |

### Dataset metadata

`GET /dataset` returns one metadata object or HTTP 200 with the exact JSON body `null` before the first successful dataset import. Use the metadata embedded in a recommendation response when labeling that result. An import can finish between fetching metadata and submitting a draft.

| Field | Type | Required | Nullable | Meaning |
| --- | --- | --- | --- | --- |
| `source` | string | yes | no | `synthetic_demo` or `opendota` |
| `period_start` | string (date-time) | yes | no | Inclusive beginning of the requested date range, UTC |
| `period_end` | string (date-time) | yes | no | Exclusive end of the requested date range, UTC |
| `unique_match_count` | integer | yes | no | Number of distinct valid matches imported |
| `imported_at` | string (date-time) | yes | no | UTC publication timestamp, changes on reimport |
| `demo` | boolean | yes | no | Whether the data is synthetic |

OpenDota supplies a sample of public matches. The date range describes the import filter. Coverage also depends on the number of pages scanned and the lineups returned by OpenDota.

### Recommendation request

Send `Content-Type: application/json` with the following object.

| Field | Type | Required | Nullable | Rules |
| --- | --- | --- | --- | --- |
| `position` | integer | yes | no | 1–5, the position for which the player picked their pool |
| `hero_pool` | integer[] | yes | no | At least one unique hero ID |
| `ally_picks` | integer[] | yes | no | 0–5 unique hero IDs |
| `enemy_picks` | integer[] | yes | no | 0–5 unique hero IDs |
| `bans` | integer[] | yes | no | 0 or more unique hero IDs |

Use JSON integers and IDs from `GET /heroes`. Picks and bans must be mutually exclusive. The pool may include picks or bans, which the server filters before ranking. Send empty arrays for lists with no entries. Position labels the pool, and all statistics are match-wide without lane, position, or rank breakdowns.

### Recommendation response

| Field | Type | Required | Nullable | Meaning |
| --- | --- | --- | --- | --- |
| `status` | string | yes | no | `ok` or `no_candidates` |
| `ranking_mode` | string | yes | no | `draft_score`, `baseline`, or `none` |
| `dataset` | Dataset | yes | no | Metadata for the dataset used by the ranker |
| `recommendations` | Recommendation[] | yes | no | 0–3 entries, in display order |

| Recommendation field | Type | Required | Nullable | Meaning |
| --- | --- | --- | --- | --- |
| `hero_id` | integer | yes | no | Catalog ID |
| `score` | number | yes | yes | Draft ranking metric, null without pair evidence |
| `baseline_win_rate` | number | yes | yes | Overall win rate in [0, 1], null if the hero has zero matches |
| `baseline_matches` | integer | yes | no | Match count for the hero, including zero |
| `explanation` | string | yes | no | Short English explanation grounded in named heroes and observed pair evidence |
| `explanation_source` | string | yes | no | `llm` or `template` |
| `evidence` | Evidence[] | yes | no | Pairs used in the hero's score, empty when unavailable |

| Evidence field | Type | Required | Nullable | Meaning |
| --- | --- | --- | --- | --- |
| `id` | string | yes | no | Stable identifier of the form `type:candidate_id:other_hero_id` |
| `type` | string | yes | no | `matchup` for opponents or `synergy` for teammates |
| `other_hero_id` | integer | yes | no | Catalog ID of the ally or enemy |
| `games` | integer | yes | no | Number of games observed for the pair, greater than zero |
| `wins` | integer | yes | no | Candidate's wins in those games, from 0 to `games` |
| `raw_win_rate` | number | yes | no | Pair win rate in [0, 1], before adjustment |
| `adjusted_delta` | number | yes | no | Pair rate minus hero baseline, shrunk by sample size |

A rate of `0.54` means 54%. A delta of `0.04` means +4 percentage points after adjustment. The score is a ranking metric, not a prediction of the match outcome. In `draft_score` mode, heroes with pair evidence come first, including heroes with negative scores. Candidates without pair evidence follow by baseline win rate, with missing baselines last. In `baseline` mode, every score is null and the same baseline ordering applies. Ties use ascending hero ID. `no_candidates` is an ordinary HTTP 200 response with `ranking_mode: "none"` and an empty array.

### Errors

HTTP 422 means the draft failed validation. Read the `detail` array, using each issue's `loc` (string and integer path segments), `msg` (display or map to a UI message), and `type` (machine-readable category). An issue may include additional keys such as `input` or `ctx`. A path of `["body"]` applies to the whole draft. `["body", "hero_pool", 0]` points to the first pool entry.

HTTP 503 has an object in `detail` with required string fields `code` and `message`. For `dataset_unavailable`, prompt the user to try again once statistics are available and preserve their draft. The server checks JSON shape before dataset availability and validates IDs against the catalog when a dataset is active.

## Copyable mock responses

These examples come from the automated test fixtures. The running API uses public OpenDota matches imported by the setup commands. The normal ranking example uses a mocked successful OpenRouter reply. Timestamps under `imported_at` vary by import.

### Demo request

~~~json
{
  "position": 2,
  "hero_pool": [13, 17, 25, 39],
  "ally_picks": [2, 5],
  "enemy_picks": [6, 26],
  "bans": [39]
}
~~~

### Dataset before import

HTTP 200

~~~json
null
~~~

### Missing dataset

HTTP 503

~~~json
{
  "detail": {
    "code": "dataset_unavailable",
    "message": "No statistics dataset has been imported."
  }
}
~~~

### Demo hero catalog

HTTP 200. This is the complete catalog for the test fixture. The synced catalog contains the current dotaconstants entries.

~~~json
[
  {"id": 1, "name": "Anti-Mage", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/antimage.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/antimage.png"},
  {"id": 2, "name": "Axe", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/axe.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/axe.png"},
  {"id": 3, "name": "Bane", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/bane.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/bane.png"},
  {"id": 4, "name": "Bloodseeker", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/bloodseeker.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/bloodseeker.png"},
  {"id": 5, "name": "Crystal Maiden", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/crystal_maiden.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/crystal_maiden.png"},
  {"id": 6, "name": "Drow Ranger", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/drow_ranger.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/drow_ranger.png"},
  {"id": 7, "name": "Earthshaker", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/earthshaker.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/earthshaker.png"},
  {"id": 8, "name": "Juggernaut", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/juggernaut.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/juggernaut.png"},
  {"id": 9, "name": "Mirana", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/mirana.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/mirana.png"},
  {"id": 10, "name": "Morphling", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/morphling.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/morphling.png"},
  {"id": 11, "name": "Shadow Fiend", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/nevermore.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/nevermore.png"},
  {"id": 12, "name": "Phantom Lancer", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/phantom_lancer.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/phantom_lancer.png"},
  {"id": 13, "name": "Puck", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/puck.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/puck.png"},
  {"id": 17, "name": "Storm Spirit", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/storm_spirit.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/storm_spirit.png"},
  {"id": 25, "name": "Lina", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/lina.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/lina.png"},
  {"id": 26, "name": "Lion", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/lion.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/lion.png"},
  {"id": 39, "name": "Queen of Pain", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/queenofpain.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/queenofpain.png"},
  {"id": 44, "name": "Phantom Assassin", "image_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/phantom_assassin.png", "icon_url": "https://cdn.cloudflare.steamstatic.com/apps/dota2/images/dota_react/heroes/icons/phantom_assassin.png"}
]
~~~

### Demo dataset

HTTP 200

~~~json
{
  "source": "synthetic_demo",
  "period_start": "2025-01-01T00:00:00Z",
  "period_end": "2025-01-02T00:00:00Z",
  "unique_match_count": 28,
  "imported_at": "2026-12-14T11:12:59.643624Z",
  "demo": true
}
~~~

### Draft ranking with generated explanations

HTTP 200. Use the demo request above.

~~~json
{
  "status": "ok",
  "ranking_mode": "draft_score",
  "dataset": {
    "source": "synthetic_demo",
    "period_start": "2025-01-01T00:00:00Z",
    "period_end": "2025-01-02T00:00:00Z",
    "unique_match_count": 28,
    "imported_at": "2026-12-14T11:12:59.643624Z",
    "demo": true
  },
  "recommendations": [
    {
      "hero_id": 13,
      "score": 0.04411764705882353,
      "baseline_win_rate": 0.375,
      "baseline_matches": 8,
      "evidence": [
        {
          "id": "matchup:13:6",
          "type": "matchup",
          "other_hero_id": 6,
          "games": 4,
          "wins": 3,
          "raw_win_rate": 0.75,
          "adjusted_delta": 0.04411764705882353
        },
        {
          "id": "matchup:13:26",
          "type": "matchup",
          "other_hero_id": 26,
          "games": 4,
          "wins": 3,
          "raw_win_rate": 0.75,
          "adjusted_delta": 0.04411764705882353
        },
        {
          "id": "synergy:13:2",
          "type": "synergy",
          "other_hero_id": 2,
          "games": 4,
          "wins": 3,
          "raw_win_rate": 0.75,
          "adjusted_delta": 0.04411764705882353
        },
        {
          "id": "synergy:13:5",
          "type": "synergy",
          "other_hero_id": 5,
          "games": 4,
          "wins": 3,
          "raw_win_rate": 0.75,
          "adjusted_delta": 0.04411764705882353
        }
      ],
      "explanation": "Observed win rate against Drow Ranger was above baseline; the sample is limited.",
      "explanation_source": "llm"
    },
    {
      "hero_id": 25,
      "score": 0.014705882352941176,
      "baseline_win_rate": 0.375,
      "baseline_matches": 8,
      "evidence": [
        {
          "id": "matchup:25:6",
          "type": "matchup",
          "other_hero_id": 6,
          "games": 4,
          "wins": 2,
          "raw_win_rate": 0.5,
          "adjusted_delta": 0.014705882352941176
        },
        {
          "id": "matchup:25:26",
          "type": "matchup",
          "other_hero_id": 26,
          "games": 4,
          "wins": 2,
          "raw_win_rate": 0.5,
          "adjusted_delta": 0.014705882352941176
        },
        {
          "id": "synergy:25:2",
          "type": "synergy",
          "other_hero_id": 2,
          "games": 4,
          "wins": 2,
          "raw_win_rate": 0.5,
          "adjusted_delta": 0.014705882352941176
        },
        {
          "id": "synergy:25:5",
          "type": "synergy",
          "other_hero_id": 5,
          "games": 4,
          "wins": 2,
          "raw_win_rate": 0.5,
          "adjusted_delta": 0.014705882352941176
        }
      ],
      "explanation": "Observed win rate against Drow Ranger was above baseline; the sample is limited.",
      "explanation_source": "llm"
    },
    {
      "hero_id": 17,
      "score": -0.04411764705882353,
      "baseline_win_rate": 0.625,
      "baseline_matches": 8,
      "evidence": [
        {
          "id": "matchup:17:6",
          "type": "matchup",
          "other_hero_id": 6,
          "games": 4,
          "wins": 1,
          "raw_win_rate": 0.25,
          "adjusted_delta": -0.04411764705882353
        },
        {
          "id": "matchup:17:26",
          "type": "matchup",
          "other_hero_id": 26,
          "games": 4,
          "wins": 1,
          "raw_win_rate": 0.25,
          "adjusted_delta": -0.04411764705882353
        },
        {
          "id": "synergy:17:2",
          "type": "synergy",
          "other_hero_id": 2,
          "games": 4,
          "wins": 1,
          "raw_win_rate": 0.25,
          "adjusted_delta": -0.04411764705882353
        },
        {
          "id": "synergy:17:5",
          "type": "synergy",
          "other_hero_id": 5,
          "games": 4,
          "wins": 1,
          "raw_win_rate": 0.25,
          "adjusted_delta": -0.04411764705882353
        }
      ],
      "explanation": "Observed win rate against Drow Ranger was below baseline; the sample is limited.",
      "explanation_source": "llm"
    }
  ]
}
~~~

### Template fallback

HTTP 200. Use the same demo request. This is the response when OpenRouter returns HTTP 429. A blank key produces the same response.

~~~json
{
  "status": "ok",
  "ranking_mode": "draft_score",
  "dataset": {
    "source": "synthetic_demo",
    "period_start": "2025-01-01T00:00:00Z",
    "period_end": "2025-01-02T00:00:00Z",
    "unique_match_count": 28,
    "imported_at": "2026-12-14T11:12:59.643624Z",
    "demo": true
  },
  "recommendations": [
    {
      "hero_id": 13,
      "score": 0.04411764705882353,
      "baseline_win_rate": 0.375,
      "baseline_matches": 8,
      "evidence": [
        {
          "id": "matchup:13:6",
          "type": "matchup",
          "other_hero_id": 6,
          "games": 4,
          "wins": 3,
          "raw_win_rate": 0.75,
          "adjusted_delta": 0.04411764705882353
        },
        {
          "id": "matchup:13:26",
          "type": "matchup",
          "other_hero_id": 26,
          "games": 4,
          "wins": 3,
          "raw_win_rate": 0.75,
          "adjusted_delta": 0.04411764705882353
        },
        {
          "id": "synergy:13:2",
          "type": "synergy",
          "other_hero_id": 2,
          "games": 4,
          "wins": 3,
          "raw_win_rate": 0.75,
          "adjusted_delta": 0.04411764705882353
        },
        {
          "id": "synergy:13:5",
          "type": "synergy",
          "other_hero_id": 5,
          "games": 4,
          "wins": 3,
          "raw_win_rate": 0.75,
          "adjusted_delta": 0.04411764705882353
        }
      ],
      "explanation": "Against Drow Ranger, the observed win rate was above baseline; with Axe, the observed win rate was above baseline. Some pair samples are limited (fewer than 30 matches).",
      "explanation_source": "template"
    },
    {
      "hero_id": 25,
      "score": 0.014705882352941176,
      "baseline_win_rate": 0.375,
      "baseline_matches": 8,
      "evidence": [
        {
          "id": "matchup:25:6",
          "type": "matchup",
          "other_hero_id": 6,
          "games": 4,
          "wins": 2,
          "raw_win_rate": 0.5,
          "adjusted_delta": 0.014705882352941176
        },
        {
          "id": "matchup:25:26",
          "type": "matchup",
          "other_hero_id": 26,
          "games": 4,
          "wins": 2,
          "raw_win_rate": 0.5,
          "adjusted_delta": 0.014705882352941176
        },
        {
          "id": "synergy:25:2",
          "type": "synergy",
          "other_hero_id": 2,
          "games": 4,
          "wins": 2,
          "raw_win_rate": 0.5,
          "adjusted_delta": 0.014705882352941176
        },
        {
          "id": "synergy:25:5",
          "type": "synergy",
          "other_hero_id": 5,
          "games": 4,
          "wins": 2,
          "raw_win_rate": 0.5,
          "adjusted_delta": 0.014705882352941176
        }
      ],
      "explanation": "Against Drow Ranger, the observed win rate was above baseline; with Axe, the observed win rate was above baseline. Some pair samples are limited (fewer than 30 matches).",
      "explanation_source": "template"
    },
    {
      "hero_id": 17,
      "score": -0.04411764705882353,
      "baseline_win_rate": 0.625,
      "baseline_matches": 8,
      "evidence": [
        {
          "id": "matchup:17:6",
          "type": "matchup",
          "other_hero_id": 6,
          "games": 4,
          "wins": 1,
          "raw_win_rate": 0.25,
          "adjusted_delta": -0.04411764705882353
        },
        {
          "id": "matchup:17:26",
          "type": "matchup",
          "other_hero_id": 26,
          "games": 4,
          "wins": 1,
          "raw_win_rate": 0.25,
          "adjusted_delta": -0.04411764705882353
        },
        {
          "id": "synergy:17:2",
          "type": "synergy",
          "other_hero_id": 2,
          "games": 4,
          "wins": 1,
          "raw_win_rate": 0.25,
          "adjusted_delta": -0.04411764705882353
        },
        {
          "id": "synergy:17:5",
          "type": "synergy",
          "other_hero_id": 5,
          "games": 4,
          "wins": 1,
          "raw_win_rate": 0.25,
          "adjusted_delta": -0.04411764705882353
        }
      ],
      "explanation": "Against Drow Ranger, the observed win rate was below baseline; with Axe, the observed win rate was below baseline. Some pair samples are limited (fewer than 30 matches).",
      "explanation_source": "template"
    }
  ]
}
~~~

### Baseline request

~~~json
{
  "position": 2,
  "hero_pool": [
    13,
    17,
    44
  ],
  "ally_picks": [],
  "enemy_picks": [],
  "bans": []
}
~~~

### Baseline ranking

HTTP 200. Demo hero 44 is in the catalog and has no matches in the fixture.

~~~json
{
  "status": "ok",
  "ranking_mode": "baseline",
  "dataset": {
    "source": "synthetic_demo",
    "period_start": "2025-01-01T00:00:00Z",
    "period_end": "2025-01-02T00:00:00Z",
    "unique_match_count": 28,
    "imported_at": "2026-12-14T11:12:59.643624Z",
    "demo": true
  },
  "recommendations": [
    {
      "hero_id": 17,
      "score": null,
      "baseline_win_rate": 0.625,
      "baseline_matches": 8,
      "evidence": [],
      "explanation": "No pair evidence is available for this draft; the ranking uses overall win rate.",
      "explanation_source": "template"
    },
    {
      "hero_id": 13,
      "score": null,
      "baseline_win_rate": 0.375,
      "baseline_matches": 8,
      "evidence": [],
      "explanation": "No pair evidence is available for this draft; the ranking uses overall win rate.",
      "explanation_source": "template"
    },
    {
      "hero_id": 44,
      "score": null,
      "baseline_win_rate": null,
      "baseline_matches": 0,
      "evidence": [],
      "explanation": "No matches for this hero are available in the dataset.",
      "explanation_source": "template"
    }
  ]
}
~~~

### Unavailable pool request

~~~json
{
  "position": 2,
  "hero_pool": [
    2,
    6,
    39
  ],
  "ally_picks": [
    2,
    5
  ],
  "enemy_picks": [
    6,
    26
  ],
  "bans": [
    39
  ]
}
~~~

### No candidates

HTTP 200

~~~json
{
  "status": "no_candidates",
  "ranking_mode": "none",
  "dataset": {
    "source": "synthetic_demo",
    "period_start": "2025-01-01T00:00:00Z",
    "period_end": "2025-01-02T00:00:00Z",
    "unique_match_count": 28,
    "imported_at": "2026-12-14T11:12:59.643624Z",
    "demo": true
  },
  "recommendations": []
}
~~~

### Invalid position

HTTP 422. The demo request used `position: 6`.

~~~json
{
  "detail": [
    {
      "type": "less_than_equal",
      "loc": [
        "body",
        "position"
      ],
      "msg": "Input should be less than or equal to 5",
      "input": 6,
      "ctx": {
        "le": 5
      }
    }
  ]
}
~~~

### Unknown hero

HTTP 422. The demo request used `hero_pool: [999]`.

~~~json
{
  "detail": [
    {
      "type": "unknown_hero",
      "loc": [
        "body",
        "hero_pool",
        0
      ],
      "msg": "Unknown hero ID.",
      "input": 999
    }
  ]
}
~~~

## TypeScript fetch example

```ts
type Hero = { id: number; name: string; image_url: string; icon_url: string };

type Dataset = {
  source: string;
  period_start: string;
  period_end: string;
  unique_match_count: number;
  imported_at: string;
  demo: boolean;
};

type Draft = {
  position: 1 | 2 | 3 | 4 | 5;
  hero_pool: number[];
  ally_picks: number[];
  enemy_picks: number[];
  bans: number[];
};

type Evidence = {
  id: string;
  type: "matchup" | "synergy";
  other_hero_id: number;
  games: number;
  wins: number;
  raw_win_rate: number;
  adjusted_delta: number;
};

type Recommendation = {
  hero_id: number;
  score: number | null;
  baseline_win_rate: number | null;
  baseline_matches: number;
  explanation: string;
  explanation_source: "llm" | "template";
  evidence: Evidence[];
};

type DraftResult = {
  status: "ok" | "no_candidates";
  ranking_mode: "draft_score" | "baseline" | "none";
  dataset: Dataset;
  recommendations: Recommendation[];
};

type ValidationIssue = { loc: (string | number)[]; msg: string; type: string };
type RecommendationReply =
  | { kind: "result"; result: DraftResult }
  | { kind: "validation"; issues: ValidationIssue[] }
  | { kind: "unavailable"; message: string };

const baseUrl = "http://127.0.0.1:8000";

async function loadDraftInputs(): Promise<{ heroes: Hero[]; dataset: Dataset | null }> {
  const [heroesResponse, datasetResponse] = await Promise.all([
    fetch(`${baseUrl}/heroes`),
    fetch(`${baseUrl}/dataset`),
  ]);
  if (!heroesResponse.ok || !datasetResponse.ok) {
    throw new Error("Could not load draft inputs.");
  }
  const heroes: Hero[] = await heroesResponse.json();
  const dataset: Dataset | null = await datasetResponse.json();
  return { heroes, dataset };
}

async function recommend(draft: Draft, signal: AbortSignal): Promise<RecommendationReply> {
  const response = await fetch(`${baseUrl}/draft/recommendations`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(draft),
    signal,
  });
  if (response.status === 422) {
    const body: { detail: ValidationIssue[] } = await response.json();
    return { kind: "validation", issues: body.detail };
  }
  if (response.status === 503) {
    const body: { detail: { code: "dataset_unavailable"; message: string } } =
      await response.json();
    return { kind: "unavailable", message: body.detail.message };
  }
  if (!response.ok) throw new Error(`Draft request failed (HTTP ${response.status}).`);
  const result: DraftResult = await response.json();
  return { kind: "result", result };
}
```

## UI request flow

1. Load the catalog and dataset metadata in parallel. Resolve IDs to names and artwork through the catalog. If the dataset body is `null`, show that statistics are unavailable and keep the user’s draft editable.
2. Submit a snapshot of the current draft and show a loading state. Keep an incrementing request revision and an `AbortController`. On a new submit, increment the revision, abort the previous request, and give the new request its revision and signal.
3. On any draft edit, increment the revision, abort the pending request, and mark visible recommendations stale. Apply a result, error, or loading-state cleanup only if its revision still matches the current revision. This guard also handles a late response that completes before the abort takes effect.
4. Render up to three recommendations in the order returned. For `no_candidates`, show a clear empty state and let the user edit the pool or the draft. For HTTP 422, highlight the offending fields. For HTTP 503 or a transport error, preserve the current inputs and allow a retry.
5. Use the response's `dataset.demo` flag to label synthetic data. Show counts beside rates and deltas so the user can see small samples. Use a missing-statistics label for a null baseline or score. For `baseline` mode, label the ordering as overall win rate and leave pair evidence empty. Display the English explanation as plain text for both sources and render exact numbers from the response fields.

The JSON blocks above are complete mock bodies. Pair them with their documented HTTP status in a fetch mock or a development proxy.

Pair-based template explanations identify the strongest observed matchup and synergy by adjusted delta. They flag cited pairs with fewer than 30 matches as limited samples. Generated explanations receive hero names and the same evidence and are validated against the candidate and evidence IDs.
