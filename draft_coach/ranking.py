from dataclasses import dataclass
from statistics import mean

from .config import DEFAULT_SHRINKAGE_GAMES
from .models import Draft, Evidence, EvidenceType, RankedHero, RankingMode


@dataclass(frozen=True)
class Counts:
    games: int
    wins: int


@dataclass(frozen=True)
class Statistics:
    baselines: dict[int, Counts]
    pairs: dict[tuple[EvidenceType, int, int], Counts]


def rank(
    draft: Draft, stats: Statistics, shrinkage_games: int = DEFAULT_SHRINKAGE_GAMES
) -> tuple[RankingMode, list[RankedHero]]:
    unavailable = set(draft.ally_picks + draft.enemy_picks + draft.bans)
    candidates = []

    for hero_id in set(draft.hero_pool) - unavailable:
        baseline = stats.baselines.get(hero_id, Counts(0, 0))
        baseline_rate = baseline.wins / baseline.games if baseline.games else None
        evidence = []
        components = []
        if baseline_rate is not None:
            groups: tuple[tuple[EvidenceType, list[int], float], ...] = (
                ("matchup", draft.enemy_picks, 0.6),
                ("synergy", draft.ally_picks, 0.4),
            )
            for evidence_type, other_ids, weight in groups:
                deltas = []
                for other_id in sorted(other_ids):
                    counts = stats.pairs.get((evidence_type, hero_id, other_id))
                    if counts is None or not counts.games:
                        continue
                    rate = counts.wins / counts.games
                    delta = (rate - baseline_rate) * counts.games / (
                        counts.games + shrinkage_games
                    )
                    deltas.append(delta)
                    evidence.append(Evidence(
                        id=f"{evidence_type}:{hero_id}:{other_id}",
                        type=evidence_type,
                        other_hero_id=other_id,
                        games=counts.games,
                        wins=counts.wins,
                        raw_win_rate=rate,
                        adjusted_delta=delta,
                    ))
                if deltas:
                    components.append((mean(deltas), weight))

        score = None
        if components:
            score = sum(value * weight for value, weight in components) if len(
                components
            ) == 2 else components[0][0]
        candidates.append(RankedHero(
            hero_id=hero_id,
            score=score,
            baseline_win_rate=baseline_rate,
            baseline_matches=baseline.games,
            evidence=evidence,
        ))

    def sort_key(hero: RankedHero) -> tuple[int, float, int]:
        if hero.score is not None:
            return (0, -hero.score, hero.hero_id)
        if hero.baseline_win_rate is not None:
            return (1, -hero.baseline_win_rate, hero.hero_id)
        return (2, 0, hero.hero_id)

    candidates.sort(key=sort_key)
    if not candidates:
        return "none", []
    return ("draft_score" if candidates[0].score is not None else "baseline"), candidates[:3]
