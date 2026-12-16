# CreepStat Draft Coach

FastAPI backend for recommending the next Dota 2 hero pick from a player's pool. The ranker combines match-wide opponent and teammate results, with optional Ukrainian explanations from OpenRouter.

## Run the API with public matches

From the repository root, with Python 3.9 or later:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp -n .env.example .env
```

Add your [OpenRouter key](https://openrouter.ai/settings/keys) to `OPENROUTER_API_KEY` in `.env` to enable generated explanations. `OPENDOTA_API_KEY` is optional for public imports. Both keys live on the backend.

```sh
python -m draft_coach.cli sync-heroes
python -m draft_coach.cli import-opendota --days 7
python -m uvicorn draft_coach.api:app --reload
```

Open [Swagger UI](http://127.0.0.1:8000/docs). Run `GET /dataset` to confirm the active source is `opendota`, then use **Try it out** on `POST /draft/recommendations`. The **Mid hero pool into Luna** example is prefilled.

```sh
curl --fail-with-body http://127.0.0.1:8000/draft/recommendations \
  -H 'Content-Type: application/json' \
  --data '{"position":2,"hero_pool":[13,17,25,39],"ally_picks":[2,5],"enemy_picks":[48],"bans":[39]}'
```

See the [frontend API integration guide](docs/API.md) and the [OpenAPI schema](http://127.0.0.1:8000/openapi.json).

## Refresh public data

Run the import again to replace the active dataset. To use an explicit UTC date range, run:

```sh
python -m draft_coach.cli import-opendota --start 2026-12-07 --end 2026-12-15 --max-pages 100
```

The start is inclusive and the end is exclusive, with UTC assumed when an offset is omitted. The importer scans newest-first [OpenDota public match pages](https://opendota.apidocumentation.com/) using the smallest ID from the previous page as `less_than_match_id`. It keeps completed matches with two valid, disjoint five-hero lineups, deduplicates by match ID, and publishes the new dataset in one SQLite transaction. The importer scans up to 100 pages by default. Set `--max-pages` to adjust coverage of OpenDota's sample. Requests are spaced out when no API key is configured. A failed import leaves the previous dataset active.

Catalog sync upserts the [dotaconstants hero catalog](https://github.com/odota/dotaconstants). Existing IDs are retained for compatibility with stored data. The API server reads the active dataset and serves it without running imports during startup or requests.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_PATH` | `creepstat.sqlite3` | Local SQLite database path |
| `CORS_ORIGINS` | empty | Comma-separated allowed frontend origins |
| `SHRINKAGE_GAMES` | `30` | Nonnegative sample-size adjustment |
| `OPENDOTA_API_KEY` | empty | Optional bearer key for public OpenDota imports |
| `OPENROUTER_API_KEY` | empty | Optional key for generated explanations |
| `OPENROUTER_MODEL` | `openrouter/free` | OpenRouter model or router |

For each observed opponent or teammate pair, the ranker computes `(pair win rate - hero baseline) × games / (games + SHRINKAGE_GAMES)`. It averages matchup and synergy evidence separately. When both components are present, the score uses 60% matchup and 40% synergy. With one component, it uses that component at full weight. Across all modes, the underlying statistics cover the whole match. Position identifies the player's pool.

OpenRouter receives one structured request for the top recommendations when each has pair evidence. Ranking and evidence are computed locally. The server validates the response against the selected heroes and their evidence IDs. Successful replies are cached in the API process by normalized draft, dataset version, model, shrinkage setting, and prompt version. The backend allows up to eight seconds for routing, streamed generation, and validation, with a 600-token output budget and no retries. Missing credentials, insufficient evidence, timeouts, rate limits, and invalid provider replies use deterministic Ukrainian templates.

## Backend structure

- `draft_coach/api/` wires FastAPI, CORS, and application-scoped dependencies. Its routers group reference data and draft recommendations, and translate failures into HTTP responses.
- `draft_coach/services/` builds recommendations from a consistent data snapshot. It contains ranking and the Ukrainian explanation service.
- `draft_coach/models/` groups the shared draft, hero, dataset, and recommendation schemas by subject. Match and statistics records also live here, so imports, storage, and ranking can share their types. The HTTP error schemas live in `draft_coach/api/errors.py`.
- `draft_coach/data/` handles catalog sync, OpenDota imports, and SQLite reads and publication transactions.
- `draft_coach/cli.py` exposes the import commands. `draft_coach/config.py` loads shared application settings.

## Tests

```sh
python -m pytest -q
python -m pytest -q -s tests/test_demo_evaluation.py
```

Automated tests use local fixtures. The curated ranker check compares top-three hit rates on five manually labeled synthetic cases.
