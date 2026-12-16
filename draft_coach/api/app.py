from contextlib import AsyncExitStack, asynccontextmanager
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

        async with AsyncExitStack() as stack:
            active_explainer = explainer
            if active_explainer is None:
                active_explainer = await stack.enter_async_context(
                    Explainer(settings.openrouter_key, settings.openrouter_model)
                )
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
