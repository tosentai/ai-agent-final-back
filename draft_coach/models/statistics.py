from dataclasses import dataclass
from typing import Literal

from .dataset import Dataset

EvidenceType = Literal["matchup", "synergy"]


@dataclass(frozen=True)
class Counts:
    games: int
    wins: int


@dataclass(frozen=True)
class Statistics:
    baselines: dict[int, Counts]
    pairs: dict[tuple[EvidenceType, int, int], Counts]


@dataclass(frozen=True)
class Snapshot:
    dataset: Dataset
    version: str
    stats: Statistics
    hero_names: dict[int, str]
