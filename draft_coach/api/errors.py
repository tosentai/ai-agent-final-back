from typing import Literal

from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel

from ..models.draft import Draft


class DatasetUnavailable(BaseModel):
    code: Literal["dataset_unavailable"]
    message: str


class DatasetError(BaseModel):
    detail: DatasetUnavailable


MISSING_DATASET = DatasetUnavailable(
    code="dataset_unavailable",
    message="No statistics dataset has been imported.",
)


def invalid_heroes(draft: Draft, unknown_ids: set[int]) -> RequestValidationError:
    return RequestValidationError([
        {
            "type": "unknown_hero",
            "loc": ("body", field, index),
            "msg": "Unknown hero ID.",
            "input": hero,
        }
        for field, heroes in draft.model_dump(exclude={"position"}).items()
        for index, hero in enumerate(heroes)
        if hero in unknown_ids
    ])
