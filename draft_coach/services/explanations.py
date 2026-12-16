import asyncio
import json
import logging
import re
from collections import OrderedDict
from time import perf_counter
from typing import Annotated, Optional

import httpx
from openai import APIStatusError, APITimeoutError, AsyncOpenAI, OpenAIError
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..models.draft import Draft
from ..models.hero import HeroId
from ..models.recommendation import RankedHero, RankingMode, Recommendation

PROMPT_VERSION = "3"
NEMOTRON_NANO_OMNI = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"
SMALL_SAMPLE_GAMES = 30
CACHE_SIZE = 256
LLM_DEADLINE_SECONDS = 8.0
MAX_COMPLETION_TOKENS = 600
MAX_EXPLANATION_CHARS = 8192
logger = logging.getLogger("uvicorn.error").getChild("creepstat")
SYSTEM_PROMPT = (
    "Write one concise English explanation per candidate using only its supplied evidence. "
    "Name relevant heroes and identify the strongest observed favorable or unfavorable "
    "matchups and synergies, comparing pair win rates with the candidate's baseline. "
    "Acknowledge limited samples when citing pairs with fewer than 30 games. "
    "List the evidence IDs used in evidence_ids. Do not include IDs in prose. "
    "Describe observed tendencies, not predictions or claims about abilities, lanes, "
    "positions, ranks, tactics, or causation. Do not invent facts."
)


class InvalidExplanation(ValueError):
    pass


class Explanation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    hero_id: HeroId
    text: Annotated[str, Field(min_length=1, max_length=280)]
    evidence_ids: Annotated[list[str], Field(min_length=1)]


class ExplanationBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    explanations: Annotated[list[Explanation], Field(min_length=1, max_length=3)]


def template(hero: RankedHero, hero_names: dict[int, str]) -> str:
    if hero.baseline_win_rate is None:
        return "No matches for this hero are available in the dataset."
    if not hero.evidence:
        return "No pair evidence is available for this draft; the ranking uses overall win rate."

    parts = []
    selected = []
    for kind in ("matchup", "synergy"):
        pairs = [item for item in hero.evidence if item.type == kind]
        if not pairs:
            continue
        pair = max(pairs, key=lambda item: abs(item.adjusted_delta))
        selected.append(pair)
        name = hero_names[pair.other_hero_id]
        relation = "against" if kind == "matchup" else "with"
        direction = (
            "above" if pair.adjusted_delta > 0
            else "below" if pair.adjusted_delta < 0
            else "equal to"
        )
        parts.append(f"{relation} {name}, the observed win rate was {direction} baseline")

    text = "; ".join(parts)
    text = text[0].upper() + text[1:] + "."
    if any(pair.games < SMALL_SAMPLE_GAMES for pair in selected):
        text += " Some pair samples are limited (fewer than 30 matches)."
    return text


class Explainer:
    def __init__(self, key: str, model: str, client: Optional[AsyncOpenAI] = None):
        self.model = model
        self.client = client
        if self.client is None and key:
            self.client = AsyncOpenAI(
                api_key=key,
                base_url="https://openrouter.ai/api/v1",
                timeout=LLM_DEADLINE_SECONDS,
                max_retries=0,
            )
        self.cache: OrderedDict[tuple, dict[int, str]] = OrderedDict()

    async def __aenter__(self) -> "Explainer":
        return self

    async def __aexit__(self, exc_type, exc_value, traceback) -> None:
        if self.client is not None:
            await self.client.close()

    async def explain(
        self,
        draft: Draft,
        version: str,
        mode: RankingMode,
        ranked: list[RankedHero],
        shrinkage_games: int,
        hero_names: dict[int, str],
    ) -> list[Recommendation]:
        explanations = {}
        reason = "disabled" if self.client is None else "insufficient_evidence"
        duration_ms = 0.0
        if self.client is not None and ranked and all(hero.evidence for hero in ranked):
            key = (
                version, self.model, PROMPT_VERSION, shrinkage_games, draft.position,
                tuple(sorted(draft.hero_pool)), tuple(sorted(draft.ally_picks)),
                tuple(sorted(draft.enemy_picks)), tuple(sorted(draft.bans)),
                tuple(sorted(hero_names.items())),
            )
            cached = self.cache.get(key)
            if cached is not None:
                reason = "cache_hit"
            else:
                started = perf_counter()
                try:
                    cached = await asyncio.wait_for(self.request(mode, ranked, hero_names), LLM_DEADLINE_SECONDS)
                    if perf_counter() - started >= LLM_DEADLINE_SECONDS:
                        raise asyncio.TimeoutError
                    reason = "success" if cached else "no_response"
                except (asyncio.TimeoutError, APITimeoutError, httpx.TimeoutException):
                    cached, reason = None, "timeout"
                except APIStatusError as error:
                    cached = None
                    reason = "rate_limit" if error.status_code == 429 else f"provider_http_{error.status_code}"
                except (OpenAIError, httpx.HTTPError):
                    cached, reason = None, "provider_error"
                except InvalidExplanation as error:
                    cached, reason = None, str(error)
                except ValueError:
                    cached, reason = None, "malformed_stream"
                duration_ms = (perf_counter() - started) * 1000

            if cached is not None:
                self.cache[key] = cached
                self.cache.move_to_end(key)
                if len(self.cache) > CACHE_SIZE:
                    self.cache.popitem(last=False)
                explanations = cached

        logger.info(
            "draft_explanations model=%r llm_duration_ms=%.1f reason=%s explanation_source=%s",
            self.model, duration_ms, reason, "llm" if explanations else "template",
        )

        return [
            Recommendation(
                **hero.model_dump(),
                explanation=explanations[hero.hero_id] if hero.hero_id in explanations else template(hero, hero_names),
                explanation_source="llm" if hero.hero_id in explanations else "template",
            )
            for hero in ranked
        ]

    async def request(self, mode: RankingMode, ranked: list[RankedHero], hero_names: dict[int, str]) -> Optional[dict[int, str]]:
        if self.client is None:
            return None
        payload = {
            "ranking_mode": mode,
            "candidates": [
                {
                    "hero_id": hero.hero_id,
                    "hero_name": hero_names[hero.hero_id],
                    "baseline_win_rate": hero.baseline_win_rate,
                    "evidence": [{**item.model_dump(), "other_hero_name": hero_names[item.other_hero_id]}
                                 for item in hero.evidence],
                }
                for hero in ranked
            ],
        }
        prompt = SYSTEM_PROMPT
        extra_body = {"provider": {"allow_fallbacks": False}}
        response_options = {
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "draft_explanations",
                    "strict": True,
                    "schema": ExplanationBatch.model_json_schema(),
                },
            }
        }
        is_nemotron = self.model.removesuffix(":free") == NEMOTRON_NANO_OMNI
        if is_nemotron:
            extra_body["reasoning"] = {"enabled": False}
            response_options = {}
            skeleton = []
            for candidate in payload["candidates"]:
                pair = max(candidate["evidence"], key=lambda item: abs(item["adjusted_delta"]))
                candidate["evidence"] = [pair]
                skeleton.append({
                    "hero_id": candidate["hero_id"],
                    "text": "",
                    "evidence_ids": [pair["id"]],
                })
            prompt = (
                "Fill in each text field in this compact JSON array and return the entire "
                "array with all items, in order, without markdown. Keep all IDs. "
                "In one short English sentence per hero, name the paired hero and describe "
                "whether the observed win rate against or alongside them was above, below, "
                'or equal to baseline. Say "small sample" for fewer than 30 games. '
                "Use only supplied facts. Do not predict outcomes or make claims about "
                "abilities, lanes, or tactics. Output shape: " + json.dumps(skeleton, separators=(",", ":"))
            )

        stream = await self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": json.dumps(payload)},
            ],
            stream=True,
            max_tokens=MAX_COMPLETION_TOKENS,
            extra_body=extra_body,
            **response_options,
        )
        parts = []
        total_chars = 0
        finish_reason = None
        async with stream:
            async for chunk in stream:
                choices = getattr(chunk, "choices", None)
                if not isinstance(choices, list) or not choices:
                    continue
                choice = choices[0]
                if choice is None:
                    raise InvalidExplanation("invalid_stream_choice")
                content = getattr(getattr(choice, "delta", None), "content", None)
                if isinstance(content, str) and content:
                    total_chars += len(content)
                    if total_chars > MAX_EXPLANATION_CHARS:
                        raise InvalidExplanation("content_too_large")
                    parts.append(content)
                finish_reason = getattr(choice, "finish_reason", None)
                if finish_reason is not None:
                    break

        if finish_reason == "length":
            raise InvalidExplanation("completion_token_limit")
        if finish_reason is None:
            raise InvalidExplanation("missing_finish_reason")
        if finish_reason != "stop":
            raise InvalidExplanation("unexpected_finish_reason")
        content = "".join(parts)
        if not content.strip():
            raise InvalidExplanation("empty_content")
        try:
            document = json.loads(content)
        except json.JSONDecodeError as error:
            raise InvalidExplanation("invalid_json") from error
        if is_nemotron and isinstance(document, list):
            document = {"explanations": document}
        try:
            batch = ExplanationBatch.model_validate(document)
        except ValidationError as error:
            raise InvalidExplanation("invalid_explanation_schema") from error

        allowed = {
            candidate["hero_id"]: {pair["id"] for pair in candidate["evidence"]}
            for candidate in payload["candidates"]
        }
        small_sample_ids = {
            pair["id"]
            for candidate in payload["candidates"]
            for pair in candidate["evidence"]
            if pair["games"] < SMALL_SAMPLE_GAMES
        }
        explanations = {}
        for item in batch.explanations:
            references = set(item.evidence_ids)
            explanation = item.text.strip()
            if item.hero_id not in allowed:
                raise InvalidExplanation("unknown_candidate")
            if item.hero_id in explanations:
                raise InvalidExplanation("duplicate_candidate")
            if not references <= allowed[item.hero_id]:
                raise InvalidExplanation("unknown_evidence_reference")
            if len(references) != len(item.evidence_ids):
                raise InvalidExplanation("duplicate_evidence_reference")
            if not re.search(r"[A-Za-z]", explanation) or re.search(r"[А-Яа-яЁёІіЇїЄєҐґ]", explanation):
                raise InvalidExplanation("non_english_explanation")
            if (
                is_nemotron and references & small_sample_ids
                and not re.search(r"\b(?:small|limited) sample\b", explanation, re.IGNORECASE)
            ):
                explanation = explanation.rstrip(".") + ". Small pair sample."
            explanations[item.hero_id] = explanation
        if explanations.keys() != allowed.keys():
            raise InvalidExplanation("missing_candidate")
        return explanations
