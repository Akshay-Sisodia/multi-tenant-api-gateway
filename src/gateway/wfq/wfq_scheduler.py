from __future__ import annotations

import json
import logging
import time
import uuid
from typing import Any

import redis.asyncio as redis

from src.gateway.config import settings

logger = logging.getLogger(__name__)


class WeightedFairQueue:
    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client
        self.queue_key = settings.queue_prefix
        self.job_data_prefix = settings.job_data_prefix

    async def enqueue(
        self,
        tenant_id: str,
        payload: dict[str, Any],
        priority: int = 50,
    ) -> str:
        job_id = str(uuid.uuid4())
        now = time.time()

        score = priority * 1_000_000 + int(now * 1000)

        pipeline = self.redis.pipeline()
        pipeline.zadd(self.queue_key, {job_id: score})
        pipeline.hset(
            f"{self.job_data_prefix}{job_id}",
            mapping={
                "tenant_id": tenant_id,
                "payload": json.dumps(payload),
                "timestamp": str(now),
                "status": "queued",
            },
        )
        pipeline.expire(f"{self.job_data_prefix}{job_id}", 86400)
        await pipeline.execute()

        return job_id

    async def dequeue(self) -> dict[str, Any] | None:
        result: list[tuple[str, float]] = await self.redis.zpopmin(self.queue_key, 1)  # type: ignore[assignment]
        if not result:
            return None

        job_id, _ = result[0]
        job_data = await self.redis.hgetall(f"{self.job_data_prefix}{job_id}")

        if not job_data:
            return None

        def _decode(val: str | bytes) -> str:
            return val.decode() if isinstance(val, bytes) else val

        return {
            "job_id": job_id,
            "tenant_id": _decode(job_data[b"tenant_id"]),
            "payload": json.loads(_decode(job_data[b"payload"])),
            "timestamp": float(_decode(job_data[b"timestamp"])),
        }

    async def get_queue_length(self) -> int:
        return await self.redis.zcard(self.queue_key)

    async def get_job_status(self, job_id: str) -> str | None:
        status = await self.redis.hget(f"{self.job_data_prefix}{job_id}", "status")
        if status:
            return status.decode() if isinstance(status, bytes) else status
        return None

    async def update_job_status(self, job_id: str, status: str) -> None:
        await self.redis.hset(f"{self.job_data_prefix}{job_id}", "status", status)

    async def cleanup_job(self, job_id: str) -> None:
        await self.redis.delete(f"{self.job_data_prefix}{job_id}")
