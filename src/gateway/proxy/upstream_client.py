from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from typing import Any

import httpx

from src.gateway.config import settings

logger = logging.getLogger(__name__)

PROVIDER_CONFIGS = {
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-4", "gpt-4-turbo", "gpt-3.5-turbo"],
    },
    "anthropic": {
        "base_url": "https://api.anthropic.com/v1",
        "models": ["claude-3-opus", "claude-3-sonnet", "claude-3-haiku"],
    },
    "google": {
        "base_url": "https://generativelanguage.googleapis.com/v1",
        "models": ["gemini-pro", "gemini-ultra"],
    },
}


class UpstreamClient:
    def __init__(self) -> None:
        self.client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.request_timeout_seconds),
            follow_redirects=True,
        )

    async def proxy_stream(
        self,
        provider: str,
        api_key: str,
        body: dict[str, Any],
    ) -> AsyncGenerator[bytes, None]:
        config = PROVIDER_CONFIGS.get(provider)
        if not config:
            raise ValueError(f"Unknown provider: {provider}")

        url = f"{config['base_url']}/chat/completions"
        headers = self._get_headers(provider, api_key)

        try:
            async with self.client.stream(
                "POST", url, json=body, headers=headers
            ) as response:
                if response.status_code != 200:
                    error_body = await response.aread()
                    logger.error(
                        "Upstream error",
                        extra={
                            "provider": provider,
                            "status": response.status_code,
                            "body": error_body.decode()[:500],
                        },
                    )
                    yield error_body
                    return

                async for chunk in response.aiter_bytes():
                    yield chunk
        except httpx.TimeoutException:
            logger.error("Upstream timeout", extra={"provider": provider})
            raise
        except Exception:
            logger.exception("Upstream request failed")
            raise

    async def proxy_non_stream(
        self,
        provider: str,
        api_key: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        config = PROVIDER_CONFIGS.get(provider)
        if not config:
            raise ValueError(f"Unknown provider: {provider}")

        url = f"{config['base_url']}/chat/completions"
        headers = self._get_headers(provider, api_key)

        try:
            response = await self.client.post(url, json=body, headers=headers)
            response.raise_for_status()
            return response.json()
        except Exception:
            logger.exception("Upstream request failed")
            raise

    def _get_headers(self, provider: str, api_key: str) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
        }
        if provider == "openai":
            headers["Authorization"] = f"Bearer {api_key}"
        elif provider == "anthropic":
            headers["x-api-key"] = api_key
            headers["anthropic-version"] = "2023-06-01"
        elif provider == "google":
            headers["x-goog-api-key"] = api_key
        return headers

    async def close(self) -> None:
        await self.client.aclose()
