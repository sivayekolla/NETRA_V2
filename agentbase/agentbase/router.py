"""omnirout client.

omnirout exposes an OpenAI-compatible surface and routes to whichever
upstream model is healthy, so the agents name a *capability* — fast,
reasoning, coding — rather than a specific model. Model ids come from
omnirout/working_models.txt.

The wrapper degrades rather than fails: if the router is unreachable, the
call returns None and the caller falls back to its deterministic rules. An
LLM outage must never take the site's maintenance loop down with it.
"""

from __future__ import annotations

import logging
import os

import httpx

log = logging.getLogger(__name__)

BASE_URL = os.getenv("OMNIROUT_BASE_URL", "https://api.omnirout.ai/v1")
API_KEY = os.getenv("OMNIROUT_API_KEY", "")

MODELS = {
    "fast": os.getenv("AGENT_MODEL_FAST", "auto/best-fast"),
    "reasoning": os.getenv("AGENT_MODEL_REASONING", "auto/best-reasoning"),
    "coding": os.getenv("AGENT_MODEL_CODING", "auto/best-coding"),
}

TIMEOUT = httpx.Timeout(30.0, connect=5.0)


class Router:
    def __init__(self) -> None:
        self._client: httpx.AsyncClient | None = None
        self.tokens_used = 0

    async def _ensure(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=BASE_URL,
                timeout=TIMEOUT,
                headers={"Authorization": f"Bearer {API_KEY}"},
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    @property
    def enabled(self) -> bool:
        return bool(API_KEY)

    async def ask(
        self,
        prompt: str,
        *,
        capability: str = "fast",
        system: str | None = None,
        max_tokens: int = 600,
    ) -> str | None:
        """Single-turn completion. Returns None if the router is unavailable."""
        if not self.enabled:
            return None

        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})

        try:
            client = await self._ensure()
            response = await client.post(
                "/chat/completions",
                json={
                    "model": MODELS.get(capability, MODELS["fast"]),
                    "messages": messages,
                    "max_tokens": max_tokens,
                    "temperature": 0.2,
                },
            )
            response.raise_for_status()
            body = response.json()

            usage = body.get("usage") or {}
            self.tokens_used += int(usage.get("total_tokens", 0))

            return body["choices"][0]["message"]["content"]
        except (httpx.HTTPError, KeyError, IndexError, ValueError) as exc:
            log.warning("omnirout call failed (%s); using deterministic path", exc)
            return None


router = Router()
