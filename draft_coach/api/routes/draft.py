from typing import Annotated

from fastapi import APIRouter, Body, HTTPException, status

from ...data.storage import UnknownHeroes
from ...models.draft import Draft
from ...models.recommendation import DraftResult
from ...services.recommendations import DatasetUnavailableError
from ..dependencies import RecommendationDependency
from ..errors import MISSING_DATASET, DatasetError, invalid_heroes

router = APIRouter(prefix="/draft", tags=["Draft"])

DRAFT_EXAMPLES = {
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
}


@router.post(
    "/recommendations",
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": DatasetError,
            "description": "No statistics dataset is active.",
        },
    },
)
async def recommendations(
    draft: Annotated[Draft, Body(openapi_examples=DRAFT_EXAMPLES)],
    service: RecommendationDependency,
) -> DraftResult:
    try:
        return await service.recommend(draft)
    except UnknownHeroes as error:
        raise invalid_heroes(draft, error.ids) from error
    except DatasetUnavailableError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MISSING_DATASET.model_dump(),
        ) from error
