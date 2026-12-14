from typing import Annotated, Literal, Optional

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

HeroId = Annotated[int, Field(strict=True, gt=0)]
Rate = Annotated[float, Field(ge=0, le=1)]
EvidenceType = Literal["matchup", "synergy"]
RankingMode = Literal["draft_score", "baseline", "none"]
DatasetSource = Literal["synthetic_demo", "opendota"]


class Hero(BaseModel):
    id: HeroId
    name: str
    image_url: str
    icon_url: str


class Dataset(BaseModel):
    source: DatasetSource
    period_start: AwareDatetime
    period_end: AwareDatetime
    unique_match_count: Annotated[int, Field(gt=0)]
    imported_at: AwareDatetime
    demo: bool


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


class Evidence(BaseModel):
    id: str
    type: EvidenceType
    other_hero_id: HeroId
    games: Annotated[int, Field(gt=0)]
    wins: Annotated[int, Field(ge=0)]
    raw_win_rate: Rate
    adjusted_delta: float


class RankedHero(BaseModel):
    hero_id: HeroId
    score: Optional[float]
    baseline_win_rate: Optional[Rate]
    baseline_matches: Annotated[int, Field(ge=0)]
    evidence: list[Evidence]


class Recommendation(RankedHero):
    explanation: str
    explanation_source: Literal["llm", "template"]


class DraftResult(BaseModel):
    status: Literal["ok", "no_candidates"]
    ranking_mode: RankingMode
    dataset: Dataset
    recommendations: Annotated[list[Recommendation], Field(max_length=3)]


class DatasetUnavailable(BaseModel):
    code: Literal["dataset_unavailable"]
    message: str


class DatasetError(BaseModel):
    detail: DatasetUnavailable
