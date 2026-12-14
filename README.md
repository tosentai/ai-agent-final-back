# CreepStat Draft Coach

FastAPI backend for recommending the next Dota 2 hero pick from a player's pool. The ranker combines match-wide opponent and teammate results, with optional Ukrainian explanations from OpenRouter.

## Run the local demo

From the repository root, with Python 3.9 or later:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
python -m draft_coach.cli load-demo
python -m uvicorn draft_coach.api:app --reload
```

The demo loads 28 synthetic matches and the hero catalog they use. Once dependencies are installed, loading the fixtures and serving recommendations work offline with a blank OpenRouter key.

```sh
curl --fail-with-body http://127.0.0.1:8000/draft/recommendations \
  -H 'Content-Type: application/json' \
  --data '{"position":2,"hero_pool":[13,17,25,39],"ally_picks":[2,5],"enemy_picks":[6,26],"bans":[39]}'
```

The demo ranks Puck (13), Lina (25), and Storm Spirit (17), in that order. Submit the request again with `"bans":[39,13]` to get Lina and Storm Spirit.

See the [frontend API integration guide](docs/API.md), [Swagger UI](http://127.0.0.1:8000/docs), and [OpenAPI schema](http://127.0.0.1:8000/openapi.json).

## Import public data

```sh
python -m draft_coach.cli sync-heroes
python -m draft_coach.cli import-opendota --start 2026-12-13 --end 2026-12-15 --max-pages 20
```

Choose dates close to the time of import for a small page budget. Use ISO 8601 dates or timestamps. The start is inclusive and the end is exclusive, with UTC assumed when an offset is omitted. The importer scans newest-first [OpenDota public match pages](https://opendota.apidocumentation.com/) using the smallest match ID from the previous page as `less_than_match_id`. It filters by start time and keeps completed matches with two valid, disjoint five-hero lineups. It skips invalid records, deduplicates by match ID, and publishes only after the scan succeeds. Transient HTTP errors and timeouts get bounded retries. The page cap and OpenDota's sampling determine coverage. The new dataset replaces the previous one in a single SQLite transaction. A failed import leaves the previous dataset active.

Catalog sync upserts the [dotaconstants hero catalog](https://github.com/odota/dotaconstants). Existing IDs are retained for compatibility with stored data. Demo loading uses a bundled subset from that catalog and replaces the active statistics. Use a separate `DATABASE_PATH` if you need public and demo databases side by side. The API server never runs an import on startup or during a request.

## Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATABASE_PATH` | `creepstat.sqlite3` | Local SQLite database path |
| `CORS_ORIGINS` | empty | Comma-separated allowed frontend origins |
| `SHRINKAGE_GAMES` | `30` | Nonnegative sample-size adjustment |
| `OPENROUTER_API_KEY` | empty | Optional key for generated explanations |
| `OPENROUTER_MODEL` | `openrouter/free` | OpenRouter model or router |

For each observed opponent or teammate pair, the ranker computes `(pair win rate - hero baseline) × games / (games + SHRINKAGE_GAMES)`. It averages matchup and synergy evidence separately. When both components are present, the score uses 60% matchup and 40% synergy. With one component, it uses that component at full weight. Across all modes, the underlying statistics cover the whole match. Position identifies the player's pool.

OpenRouter receives one structured request for the top recommendations when each has pair evidence. Ranking and evidence are computed locally. The server validates the response against the selected heroes and their evidence IDs. Successful replies are cached in the API process by normalized draft, dataset version, model, shrinkage setting, and prompt version. Missing credentials, insufficient evidence, timeouts, rate limits, and invalid provider replies use deterministic Ukrainian templates.

## Tests and curated demo evaluation

```sh
python -m pytest -q
python -m pytest -q -s tests/test_demo_evaluation.py
```

The five fixed demo drafts have manually defined acceptable picks. A draft counts as a hit when its top three include at least one acceptable pick. The draft ranker hits **5/5 (100%)** and the baseline win-rate sorter hits **4/5 (80%)** on the same synthetic dataset. This small curated evaluation illustrates the scoring behavior. It does not measure performance in live drafts.
