import json
import re
from collections import OrderedDict
from threading import Lock
from typing import Annotated, Optional

from openai import OpenAI, OpenAIError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..models.draft import Draft
from ..models.hero import HeroId
from ..models.recommendation import RankedHero, RankingMode, Recommendation

PROMPT_VERSION = "1"
CACHE_SIZE = 256
SYSTEM_PROMPT = (
    "Write one short Ukrainian explanation for each supplied hero. "
    "Use only that hero's evidence, and list the IDs you used in evidence_ids. "
    "Do not include IDs or exact numbers in the prose. "
    "Describe sample-based tendencies without predicting the next match or making claims "
    "about lanes, roles, ranks, or causation."
)


class Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hero_id: HeroId
    text: Annotated[str, Field(min_length=1, max_length=280)]
    evidence_ids: Annotated[list[str], Field(min_length=1)]


class ExplanationBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    explanations: Annotated[list[Explanation], Field(min_length=1, max_length=3)]


def template(hero: RankedHero) -> str:
    if hero.baseline_win_rate is None:
        return "У вибірці немає матчів із цим героєм."
    if not hero.evidence:
        return "Для цього драфту бракує статистики пар. Є загальна частка перемог героя."
    if hero.score == 0:
        return "Сумарна оцінка взаємодій у цьому драфті нейтральна."
    strongest = max(hero.evidence, key=lambda item: abs(item.adjusted_delta))
    if strongest.type == "matchup":
        matchup = "проти одного з обраних суперників"
    else:
        matchup = "разом з одним із обраних союзників"
    direction = "вища" if strongest.adjusted_delta > 0 else "нижча"
    return f"У вибірці частка перемог {matchup} {direction} за загальну частку перемог героя."


class Explainer:
    def __init__(self, key: str, model: str, client: Optional[OpenAI] = None):
        self.model = model
        self.client = client
        if self.client is None and key:
            self.client = OpenAI(
                api_key=key,
                base_url="https://openrouter.ai/api/v1",
                timeout=8.0,
                max_retries=0,
            )
        self.cache: OrderedDict[tuple, dict[int, str]] = OrderedDict()
        self.lock = Lock()

    def __enter__(self) -> "Explainer":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        if self.client is not None:
            self.client.close()

    def explain(
        self,
        draft: Draft,
        version: str,
        mode: RankingMode,
        ranked: list[RankedHero],
        shrinkage_games: int,
    ) -> list[Recommendation]:
        explanations = {}
        if self.client is not None and ranked and all(hero.evidence for hero in ranked):
            key = (
                version, self.model, PROMPT_VERSION, shrinkage_games, draft.position,
                tuple(sorted(draft.hero_pool)), tuple(sorted(draft.ally_picks)),
                tuple(sorted(draft.enemy_picks)), tuple(sorted(draft.bans)),
            )
            with self.lock:
                cached = self.cache.get(key)
                if cached is not None:
                    self.cache.move_to_end(key)
            if cached is None:
                cached = self.request(mode, ranked)
                if cached is not None:
                    with self.lock:
                        self.cache[key] = cached
                        self.cache.move_to_end(key)
                        if len(self.cache) > CACHE_SIZE:
                            self.cache.popitem(last=False)
            explanations = cached or {}

        return [
            Recommendation(
                **hero.model_dump(),
                explanation=explanations[hero.hero_id] if hero.hero_id in explanations else template(hero),
                explanation_source="llm" if hero.hero_id in explanations else "template",
            )
            for hero in ranked
        ]

    def request(self, mode: RankingMode, ranked: list[RankedHero]) -> Optional[dict[int, str]]:
        if self.client is None:
            return None
        payload = {
            "ranking_mode": mode,
            "candidates": [
                {
                    "hero_id": hero.hero_id,
                    "baseline_win_rate": hero.baseline_win_rate,
                    "evidence": [item.model_dump() for item in hero.evidence],
                }
                for hero in ranked
            ],
        }
        try:
            result = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": json.dumps(payload)},
                ],
                response_format={
                    "type": "json_schema",
                    "json_schema": {
                        "name": "draft_explanations",
                        "strict": True,
                        "schema": ExplanationBatch.model_json_schema(),
                    },
                },
            )
            choices = getattr(result, "choices", None)
            if not isinstance(choices, list) or not choices:
                return None
            message = getattr(choices[0], "message", None)
            content = getattr(message, "content", None)
            if not isinstance(content, str) or not content:
                return None
            batch = ExplanationBatch.model_validate_json(content)
        except (OpenAIError, ValidationError):
            return None

        allowed = {hero.hero_id: {item.id for item in hero.evidence} for hero in ranked}
        explanations = {}
        for item in batch.explanations:
            references = set(item.evidence_ids)
            explanation = item.text.strip()
            if (
                item.hero_id not in allowed
                or item.hero_id in explanations
                or not references <= allowed[item.hero_id]
                or len(references) != len(item.evidence_ids)
                or not re.search(r"[А-Яа-яІіЇїЄєҐґ]", explanation)
                or re.search(r"[0-9ЁёЪъЫыЭэ]", explanation)
            ):
                return None
            explanations[item.hero_id] = explanation
        return explanations if explanations.keys() == allowed.keys() else None
