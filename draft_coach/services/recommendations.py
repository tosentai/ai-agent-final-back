import logging
from time import perf_counter

from starlette.concurrency import run_in_threadpool

from ..data.storage import Store
from ..models.draft import Draft
from ..models.recommendation import DraftResult, RankedHero, RankingMode
from ..models.statistics import Snapshot
from .explanations import Explainer
from .ranking import rank


logger = logging.getLogger("uvicorn.error").getChild("creepstat")


class DatasetUnavailableError(RuntimeError):
    pass


class RecommendationService:
    def __init__(self, store: Store, explainer: Explainer, *, shrinkage_games: int):
        self.store = store
        self.explainer = explainer
        self.shrinkage_games = shrinkage_games

    def _rank_draft(self, draft: Draft) -> tuple[Snapshot, RankingMode, list[RankedHero]]:
        snapshot = self.store.snapshot(draft)
        if snapshot is None:
            raise DatasetUnavailableError

        mode, ranked = rank(draft, snapshot.stats, self.shrinkage_games)
        return snapshot, mode, ranked

    async def recommend(self, draft: Draft) -> DraftResult:
        started = perf_counter()
        snapshot, mode, ranked = await run_in_threadpool(self._rank_draft, draft)
        logger.info("draft_ranking duration_ms=%.1f", (perf_counter() - started) * 1000)
        recommendations = await self.explainer.explain(
            draft, snapshot.version, mode, ranked, self.shrinkage_games, snapshot.hero_names
        )
        return DraftResult(
            status="ok" if ranked else "no_candidates",
            ranking_mode=mode,
            dataset=snapshot.dataset,
            recommendations=recommendations,
        )
