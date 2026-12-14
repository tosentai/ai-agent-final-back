from dataclasses import dataclass


@dataclass(frozen=True)
class Match:
    match_id: int
    start_time: int
    radiant_win: bool
    radiant_team: tuple[int, ...]
    dire_team: tuple[int, ...]
