from contextlib import asynccontextmanager, nullcontext
from typing import AsyncIterator, Optional

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ..config import Settings
from ..data.storage import Store
from ..services.explanations import Explainer
from ..services.recommendations import RecommendationService
from .routes import draft, reference


def create_app(
    settings: Optional[Settings] = None, *, explainer: Optional[Explainer] = None
) -> FastAPI:
    settings = settings or Settings.from_env()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        store = Store(settings.database_path)
        store.initialize()

        # An injected explainer remains owned by its caller.
        explainer_context = (
            nullcontext(explainer)
            if explainer is not None
            else Explainer(settings.openrouter_key, settings.openrouter_model)
        )
        with explainer_context as active_explainer:
            app.state.store = store
            app.state.recommendation_service = RecommendationService(
                store, active_explainer, shrinkage_games=settings.shrinkage_games
            )
            yield

    app = FastAPI(title="CreepStat Draft Coach", version="1.0.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    app.include_router(reference.router)
    app.include_router(draft.router)
    return app


app = create_app()
