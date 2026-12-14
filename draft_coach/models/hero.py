from typing import Annotated

from pydantic import BaseModel, Field

HeroId = Annotated[int, Field(strict=True, gt=0)]


class Hero(BaseModel):
    id: HeroId
    name: str
    image_url: str
    icon_url: str
