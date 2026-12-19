"""Async OpenAI-compatible LLMProvider implementation."""

from __future__ import annotations

import json
from typing import Any

import httpx

from monday_briefing.config import LLMConfig


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


class OpenAICompatibleLLMProvider:
    """LLMProvider calling any OpenAI-compatible `/chat/completions` endpoint."""

    def __init__(
        self,
        config: LLMConfig | None = None,
        *,
        api_key: str | None = None,
        model: str | None = None,
        base_url: str | None = None,
        temperature: float | None = None,
        timeout_seconds: float | None = None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        cfg = config or LLMConfig()
        self.api_key = api_key if api_key is not None else cfg.api_key
        self.model = model if model is not None else cfg.model
        self.base_url = (base_url if base_url is not None else cfg.base_url).rstrip("/")
        self.temperature = temperature if temperature is not None else cfg.temperature
        self.timeout_seconds = (
            timeout_seconds if timeout_seconds is not None else cfg.timeout_seconds
        )
        self._external_client = client

    async def complete_json(
        self,
        system: str,
        prompt: str,
        schema: dict[str, Any],
    ) -> dict[str, Any]:
        """Generate a structured JSON response conforming to `schema`."""
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "structured_response",
                    "strict": True,
                    "schema": schema,
                },
            },
        }
        content = await self._post_chat_completion(payload)
        return dict(json.loads(_strip_json_fences(content)))

    async def complete_text(self, system: str, prompt: str) -> str:
        """Generate a plain-text or markdown completion."""
        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
        }
        return (await self._post_chat_completion(payload)).strip()

    async def _post_chat_completion(self, payload: dict[str, Any]) -> str:
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        if self._external_client is not None:
            response = await self._external_client.post(
                url, headers=headers, json=payload, timeout=self.timeout_seconds
            )
        else:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(url, headers=headers, json=payload)

        response.raise_for_status()
        body = response.json()
        return str(body["choices"][0]["message"]["content"])
