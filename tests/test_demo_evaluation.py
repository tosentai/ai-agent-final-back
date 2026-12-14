from draft_coach.models import Draft
from draft_coach.models.statistics import Statistics
from draft_coach.services.ranking import rank

POOL = [13, 17, 25, 39]
# Acceptable picks are manual labels for these synthetic scenarios.
EXAMPLES = (
    ("Axe and Crystal Maiden into Drow Ranger and Lion", [2, 5], [6, 26], [], {25}),
    ("Axe into Lion", [2], [26], [], {13, 25}),
    ("Bloodseeker into Shadow Fiend", [4], [11], [], {17, 39}),
    ("Target draft with Puck banned", [2, 5], [6, 26], [13], {25}),
    ("Opening draft with no picks", [], [], [], {39}),
)


def test_curated_demo_top_three_hit_rates(demo_store):
    draft_hits, baseline_hits = 0, 0
    for _, allies, enemies, bans, acceptable in EXAMPLES:
        draft = Draft(position=2, hero_pool=POOL, ally_picks=allies, enemy_picks=enemies, bans=bans)
        stats = demo_store.snapshot(draft).stats
        _, ranked = rank(draft, stats)
        _, baseline = rank(draft, Statistics(stats.baselines, {}))
        draft_hits += bool(acceptable & {hero.hero_id for hero in ranked})
        baseline_hits += bool(acceptable & {hero.hero_id for hero in baseline})

    print(f"Curated demo top-3 hit rate: draft {draft_hits}/{len(EXAMPLES)}, "
          f"baseline {baseline_hits}/{len(EXAMPLES)}")
    assert (draft_hits, baseline_hits) == (5, 4)
