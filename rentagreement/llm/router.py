"""LLMRouter: cache lookup, ordered provider fallback, schema validation and cost metering."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, ValidationError

from rentagreement.config import Settings
from rentagreement.errors import ProviderError
from rentagreement.llm.cache import LLMCache, build_cache, cache_key
from rentagreement.llm.providers import (
    AnthropicProvider,
    Completion,
    LLMProvider,
    OllamaProvider,
    OpenAIProvider,
    extract_json,
)

log = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class LLMCall(BaseModel):
    task: str
    provider: str
    model: str
    cached: bool
    input_tokens: int = 0
    output_tokens: int = 0
    cost_inr: Decimal = Decimal(0)
    latency_ms: int = 0


@dataclass(frozen=True)
class LLMOutcome(Generic[T]):
    value: T
    call: LLMCall


class UsageMeter:
    """Process-wide counters exposed at /metrics/llm."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.calls = 0
        self.cache_hits = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.cost_inr = Decimal(0)
        self.by_provider: dict[str, int] = {}

    def record(self, call: LLMCall) -> None:
        with self._lock:
            self.calls += 1
            if call.cached:
                self.cache_hits += 1
            self.tokens_in += call.input_tokens
            self.tokens_out += call.output_tokens
            self.cost_inr += call.cost_inr
            if not call.cached:
                self.by_provider[call.provider] = self.by_provider.get(call.provider, 0) + 1

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "calls": self.calls,
                "cache_hits": self.cache_hits,
                "cache_hit_rate": round(self.cache_hits / self.calls, 3) if self.calls else None,
                "tokens_in": self.tokens_in,
                "tokens_out": self.tokens_out,
                "cost_inr": str(self.cost_inr.quantize(Decimal("0.0001"))),
                "by_provider": dict(self.by_provider),
            }


class LLMRouter:
    """Cache -> local Ollama -> cheap hosted fallbacks. Output is schema-validated or rejected."""

    def __init__(
        self,
        providers: list[LLMProvider],
        cache: LLMCache,
        *,
        ttl_s: int,
        usd_to_inr: Decimal,
        meter: UsageMeter | None = None,
    ) -> None:
        self.providers = providers
        self.cache = cache
        self.ttl_s = ttl_s
        self.usd_to_inr = usd_to_inr
        self.meter = meter or UsageMeter()

    @property
    def available(self) -> bool:
        return bool(self.providers)

    def generate(
        self,
        *,
        task: str,
        prompt_version: str,
        system: str,
        user: str,
        cache_payload: dict[str, Any],
        output_model: type[T],
    ) -> LLMOutcome[T]:
        key = cache_key(task, prompt_version, cache_payload)
        if (hit := self.cache.get(key)) is not None:
            try:
                value = output_model.model_validate(hit["value"])
                call = LLMCall(task=task, provider=hit["provider"], model=hit["model"], cached=True)
                self.meter.record(call)
                return LLMOutcome(value=value, call=call)
            except ValidationError:
                log.warning("stale cache entry ignored", extra={"task": task})

        schema = output_model.model_json_schema()
        errors: list[str] = []
        for provider in self.providers:
            started = time.perf_counter()
            try:
                completion = provider.complete_json(system, user, schema)
            except ProviderError as exc:
                errors.append(f"{provider.name}: {str(exc)[:200]}")
                log.warning("llm provider failed", extra={"provider": provider.name, "task": task})
                continue
            call = self._to_call(task, completion, started)
            try:
                value = output_model.model_validate(extract_json(completion.text))
            except (ValidationError, ValueError, KeyError) as exc:
                self.meter.record(call)  # billed even though the answer is unusable
                errors.append(f"{provider.name}: invalid output: {str(exc)[:200]}")
                log.warning("llm output rejected", extra={"provider": provider.name, "task": task})
                continue
            self.cache.set(
                key,
                {"value": value.model_dump(mode="json"), "provider": call.provider, "model": call.model},
                self.ttl_s,
            )
            self.meter.record(call)
            log.info("llm call", extra=call.model_dump(mode="json"))
            return LLMOutcome(value=value, call=call)

        raise ProviderError("llm", "all providers failed: " + ("; ".join(errors) or "none configured"))

    def _to_call(self, task: str, completion: Completion, started: float) -> LLMCall:
        return LLMCall(
            task=task,
            provider=completion.provider,
            model=completion.model,
            cached=False,
            input_tokens=completion.input_tokens,
            output_tokens=completion.output_tokens,
            cost_inr=(completion.cost_usd() * self.usd_to_inr).quantize(Decimal("0.0001")),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )


def build_router(settings: Settings) -> LLMRouter:
    providers: list[LLMProvider] = []
    if settings.llm_enabled:
        for name in settings.llm_provider_order:
            if name == "ollama" and settings.ollama_base_url:
                providers.append(
                    OllamaProvider(settings.ollama_base_url, settings.ollama_model, settings.llm_timeout_s)
                )
            elif name == "openai" and settings.openai_api_key:
                providers.append(
                    OpenAIProvider(
                        settings.openai_api_key.get_secret_value(),
                        settings.openai_model,
                        settings.llm_timeout_s,
                    )
                )
            elif name == "anthropic" and settings.anthropic_api_key:
                providers.append(
                    AnthropicProvider(
                        settings.anthropic_api_key.get_secret_value(),
                        settings.anthropic_model,
                        settings.llm_timeout_s,
                    )
                )
    return LLMRouter(
        providers,
        build_cache(settings.redis_url),
        ttl_s=settings.llm_cache_ttl_days * 86_400,
        usd_to_inr=settings.usd_to_inr,
    )
