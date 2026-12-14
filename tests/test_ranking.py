import pytest

from draft_coach.models import Draft
from draft_coach.models.statistics import Counts, Statistics
from draft_coach.services.ranking import rank


def test_weighting_averages_each_component_and_skips_missing_pairs():
    draft = Draft(
        position=2, hero_pool=[13], ally_picks=[2, 5], enemy_picks=[6, 26, 7], bans=[],
    )
    stats = Statistics(
        {13: Counts(100, 50)},
        {
            ("matchup", 13, 6): Counts(1, 1),
            ("matchup", 13, 26): Counts(30, 0),
            ("matchup", 13, 7): Counts(0, 0),
            ("synergy", 13, 2): Counts(60, 45),
        },
    )
    mode, result = rank(draft, stats)
    assert mode == "draft_score"
    hero = result[0]
    expected_matchup = (0.5 / 31 - 0.25) / 2
    expected_synergy = 0.25 * 60 / 90
    assert hero.score == pytest.approx(0.6 * expected_matchup + 0.4 * expected_synergy)
    assert [(item.other_hero_id, item.adjusted_delta) for item in hero.evidence] == [
        (6, pytest.approx(0.5 / 31)), (26, -0.25), (2, pytest.approx(expected_synergy)),
    ]
    draft = draft.model_copy(update={"enemy_picks": []})
    assert rank(draft, stats)[1][0].score == pytest.approx(expected_synergy)


def test_priority_groups_and_stable_ties():
    stats = Statistics(
        {13: Counts(10, 5), 17: Counts(10, 5), 25: Counts(10, 9)},
        {("matchup", hero, 6): Counts(2, 0) for hero in (13, 17)},
    )
    draft = Draft(position=2, hero_pool=[44, 25, 17, 13], ally_picks=[], enemy_picks=[6], bans=[])
    mode, heroes = rank(draft, stats)
    assert mode == "draft_score"
    assert [hero.hero_id for hero in heroes] == [13, 17, 25]
    assert heroes[0].score == heroes[1].score < 0
    assert heroes[-1].score is None
    reversed_draft = draft.model_copy(update={"hero_pool": list(reversed(draft.hero_pool))})
    assert rank(reversed_draft, stats) == (mode, heroes)
    baseline_draft = draft.model_copy(update={"enemy_picks": []})
    mode, heroes = rank(baseline_draft, stats)
    assert mode == "baseline"
    assert [hero.hero_id for hero in heroes] == [25, 13, 17]
