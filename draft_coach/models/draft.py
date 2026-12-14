from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .hero import HeroId


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    position: Annotated[int, Field(
        strict=True, ge=1, le=5, description="Position for which the player selected their pool."
    )]
    hero_pool: Annotated[list[HeroId], Field(min_length=1, json_schema_extra={"uniqueItems": True})]
    ally_picks: Annotated[list[HeroId], Field(max_length=5, json_schema_extra={"uniqueItems": True})]
    enemy_picks: Annotated[list[HeroId], Field(max_length=5, json_schema_extra={"uniqueItems": True})]
    bans: Annotated[list[HeroId], Field(json_schema_extra={"uniqueItems": True})]

    @field_validator("hero_pool", "ally_picks", "enemy_picks", "bans")
    @classmethod
    def unique_heroes(cls, heroes: list[int]) -> list[int]:
        if len(heroes) != len(set(heroes)):
            raise ValueError("Hero IDs must be unique within each list.")
        return heroes

    @model_validator(mode="after")
    def disjoint_draft(self) -> "Draft":
        selected = self.ally_picks + self.enemy_picks + self.bans
        if len(selected) != len(set(selected)):
            raise ValueError("Ally picks, enemy picks, and bans must be disjoint.")
        return self
