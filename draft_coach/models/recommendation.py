from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field

from .dataset import Dataset
from .hero import HeroId
from .statistics import EvidenceType

Rate = Annotated[float, Field(ge=0, le=1)]
RankingMode = Literal["draft_score", "baseline", "none"]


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
