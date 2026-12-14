from ..data.storage import Store
from ..models.draft import Draft
from ..models.recommendation import DraftResult
from .explanations import Explainer
from .ranking import rank


class DatasetUnavailableError(RuntimeError):
    pass


class RecommendationService:
    def __init__(self, store: Store, explainer: Explainer, *, shrinkage_games: int):
        self.store = store
        self.explainer = explainer
        self.shrinkage_games = shrinkage_games

    def recommend(self, draft: Draft) -> DraftResult:
        snapshot = self.store.snapshot(draft)
        if snapshot is None:
            raise DatasetUnavailableError

        mode, ranked = rank(draft, snapshot.stats, self.shrinkage_games)
        recommendations = self.explainer.explain(
            draft, snapshot.version, mode, ranked, self.shrinkage_games
        )
        return DraftResult(
            status="ok" if ranked else "no_candidates",
            ranking_mode=mode,
            dataset=snapshot.dataset,
            recommendations=recommendations,
        )
