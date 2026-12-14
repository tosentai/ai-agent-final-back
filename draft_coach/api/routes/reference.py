from typing import Optional

from fastapi import APIRouter

from ...models.dataset import Dataset
from ...models.hero import Hero
from ..dependencies import StoreDependency

router = APIRouter(tags=["Reference data"])


@router.get("/heroes")
def list_heroes(store: StoreDependency) -> list[Hero]:
    return store.heroes()


@router.get("/dataset")
def active_dataset(store: StoreDependency) -> Optional[Dataset]:
    return store.dataset()
