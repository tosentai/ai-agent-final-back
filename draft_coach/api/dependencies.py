from typing import Annotated

from fastapi import Depends, Request

from ..data.storage import Store
from ..services.recommendations import RecommendationService


def get_store(request: Request) -> Store:
    return request.app.state.store


def get_recommendation_service(request: Request) -> RecommendationService:
    return request.app.state.recommendation_service


StoreDependency = Annotated[Store, Depends(get_store)]
RecommendationDependency = Annotated[RecommendationService, Depends(get_recommendation_service)]
