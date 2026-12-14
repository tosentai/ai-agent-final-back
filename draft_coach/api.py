from contextlib import asynccontextmanager
from typing import Annotated, Optional

from fastapi import Body, FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from .config import Settings
from .explanations import Explainer
from .models import Dataset, DatasetError, DatasetUnavailable, Draft, DraftResult, Hero
from .ranking import rank
from .storage import Store, UnknownHeroes

MISSING_DATASET = DatasetUnavailable(
    code="dataset_unavailable",
    message="No statistics dataset has been imported.",
)


def create_app(
    settings: Optional[Settings] = None, *, explainer: Optional[Explainer] = None
) -> FastAPI:
    settings = settings or Settings.from_env()
    store = Store(settings.database_path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        store.initialize()
        if explainer is None:
            with Explainer(settings.openrouter_key, settings.openrouter_model) as active:
                app.state.explainer = active
                yield
        else:
            app.state.explainer = explainer
            yield

    app = FastAPI(title="CreepStat Draft Coach", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

    @app.get("/heroes")
    def list_heroes() -> list[Hero]:
        return store.heroes()

    @app.get("/dataset")
    def active_dataset() -> Optional[Dataset]:
        return store.dataset()

    @app.post(
        "/draft/recommendations",
        responses={503: {"model": DatasetError, "description": "No statistics dataset is active."}},
    )
    def recommendations(
        draft: Annotated[Draft, Body(openapi_examples={
            "mid_pick": {
                "summary": "Mid hero pool into Luna",
                "value": {
                    "position": 2,
                    "hero_pool": [13, 17, 25, 39],
                    "ally_picks": [2, 5],
                    "enemy_picks": [48],
                    "bans": [39],
                },
            },
        })],
    ) -> DraftResult:
        try:
            snapshot = store.snapshot(draft)
        except UnknownHeroes as error:
            errors = [
                {
                    "type": "unknown_hero",
                    "loc": ("body", field, index),
                    "msg": "Unknown hero ID.",
                    "input": hero,
                }
                for field, heroes in draft.model_dump(exclude={"position"}).items()
                for index, hero in enumerate(heroes)
                if hero in error.ids
            ]
            raise RequestValidationError(errors) from error
        if snapshot is None:
            raise HTTPException(status_code=503, detail=MISSING_DATASET.model_dump())

        mode, ranked = rank(draft, snapshot.stats, settings.shrinkage_games)
        results = app.state.explainer.explain(
            draft, snapshot.version, mode, ranked, settings.shrinkage_games
        )
        return DraftResult(
            status="ok" if ranked else "no_candidates",
            ranking_mode=mode,
            dataset=snapshot.dataset,
            recommendations=results,
        )

    return app


app = create_app()
