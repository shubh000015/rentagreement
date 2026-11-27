"""Ollama, OpenAI and Anthropic clients returning JSON completions over plain httpx."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import httpx

from rentagreement.errors import ProviderError

# USD per 1M tokens (input, output). Override by editing here; used only for cost reporting.
PRICING_USD_PER_MTOK: dict[str, tuple[Decimal, Decimal]] = {
    "gpt-4o-mini": (Decimal("0.15"), Decimal("0.60")),
    "claude-haiku-4-5": (Decimal("1.00"), Decimal("5.00")),
}


@dataclass(frozen=True)
class Completion:
    text: str
    provider: str
    model: str
    input_tokens: int
    output_tokens: int

    def cost_usd(self) -> Decimal:
        price_in, price_out = PRICING_USD_PER_MTOK.get(self.model, (Decimal(0), Decimal(0)))
        return (price_in * self.input_tokens + price_out * self.output_tokens) / Decimal(1_000_000)


class LLMProvider(Protocol):
    name: str

    def complete_json(self, system: str, user: str, schema: dict[str, Any]) -> Completion: ...


def extract_json(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in model output")
    value = json.loads(text[start : end + 1])
    if not isinstance(value, dict):
        raise ValueError("model output is not a JSON object")
    return value


def _raise_for(provider: str, resp: httpx.Response) -> None:
    if resp.status_code >= 400:
        raise ProviderError(
            provider,
            f"HTTP {resp.status_code}: {resp.text[:300]}",
            status_code=resp.status_code,
            retryable=resp.status_code == 429 or resp.status_code >= 500,
        )


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str, model: str, timeout_s: float) -> None:
        self._client = httpx.Client(base_url=base_url, timeout=timeout_s)
        self._model = model

    def complete_json(self, system: str, user: str, schema: dict[str, Any]) -> Completion:
        try:
            resp = self._client.post(
                "/api/chat",
                json={
                    "model": self._model,
                    "stream": False,
                    "format": schema,  # Ollama structured outputs: constrained JSON decoding
                    "options": {"temperature": 0, "num_ctx": 4096},
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": user},
                    ],
                },
            )
        except httpx.HTTPError as exc:
            raise ProviderError(self.name, f"unreachable: {exc}", retryable=True) from exc
        _raise_for(self.name, resp)
        body = resp.json()
        return Completion(
            text=body["message"]["content"],
            provider=self.name,
            model=self._model,
            input_tokens=body.get("prompt_eval_count", 0),
            output_tokens=body.get("eval_count", 0),
        )


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, model: str, timeout_s: float) -> None:
        self._client = httpx.Client(
            base_url="https://api.openai.com/v1",
            timeout=timeout_s,
            headers={"Authorization": f"Bearer {api_key}"},
        )
        self._model = model

    def complete_json(self, system: str, user: str, schema: dict[str, Any]) -> Completion:
        try:
            resp = self._client.post(
                "/chat/completions",
                json={
                    "model": self._model,
                    "temperature": 0,
                    "max_tokens": 1200,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": f"{system}\nJSON schema:\n{json.dumps(schema)}"},
                        {"role": "user", "content": user},
                    ],
                },
            )
        except httpx.HTTPError as exc:
            raise ProviderError(self.name, str(exc), retryable=True) from exc
        _raise_for(self.name, resp)
        body = resp.json()
        usage = body.get("usage", {})
        return Completion(
            text=body["choices"][0]["message"].get("content") or "",  # null on refusals
            provider=self.name,
            model=self._model,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
        )


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key: str, model: str, timeout_s: float) -> None:
        self._client = httpx.Client(
            base_url="https://api.anthropic.com/v1",
            timeout=timeout_s,
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
        )
        self._model = model

    def complete_json(self, system: str, user: str, schema: dict[str, Any]) -> Completion:
        try:
            resp = self._client.post(
                "/messages",
                json={
                    "model": self._model,
                    "max_tokens": 1200,
                    "temperature": 0,
                    "system": f"{system}\nRespond with one JSON object matching:\n{json.dumps(schema)}",
                    "messages": [{"role": "user", "content": user}],
                },
            )
        except httpx.HTTPError as exc:
            raise ProviderError(self.name, str(exc), retryable=True) from exc
        _raise_for(self.name, resp)
        body = resp.json()
        text = "".join(block.get("text", "") for block in body.get("content", []))
        usage = body.get("usage", {})
        return Completion(
            text=text,
            provider=self.name,
            model=self._model,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
        )
