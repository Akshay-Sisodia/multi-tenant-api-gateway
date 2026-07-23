from __future__ import annotations

import hashlib
import json
import logging
from typing import Any

import redis.asyncio as redis

from src.gateway.config import settings

logger = logging.getLogger(__name__)


class L1Cache:
    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client
        self.prefix = settings.cache_prefix
        self.ttl = settings.cache_ttl_seconds

    async def get(self, tenant_id: str, prompt: str) -> dict[str, Any] | None:
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
        cache_key = f"{self.prefix}:{tenant_id}:{prompt_hash}"

        cached = await self.redis.get(cache_key)
        if cached:
            logger.info("L1 cache hit", extra={"tenant": tenant_id})
            return json.loads(cached)

        logger.info("L1 cache miss", extra={"tenant": tenant_id})
        return None

    async def set(self, tenant_id: str, prompt: str, response: dict[str, Any]) -> None:
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
        cache_key = f"{self.prefix}:{tenant_id}:{prompt_hash}"
        await self.redis.setex(cache_key, self.ttl, json.dumps(response))

    async def delete(self, tenant_id: str, prompt: str) -> None:
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
        cache_key = f"{self.prefix}:{tenant_id}:{prompt_hash}"
        await self.redis.delete(cache_key)

    async def promote_from_l2(
        self, tenant_id: str, prompt: str, response: dict[str, Any]
    ) -> None:
        await self.set(tenant_id, prompt, response)
