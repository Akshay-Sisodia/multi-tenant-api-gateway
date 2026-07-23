from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from typing import Any

import redis.asyncio as redis
from prometheus_client import Counter, Histogram

logger = logging.getLogger(__name__)

_cache_hits_total = Counter(
    name="gateway_cache_hits_total",
    documentation="Cache hits by type and tenant",
    labelnames=["cache_type", "tenant"],
)

_cache_misses_total = Counter(
    name="gateway_cache_misses_total",
    documentation="Cache misses by type and tenant",
    labelnames=["cache_type", "tenant"],
)

_cache_processing_time = Histogram(
    name="gateway_cache_processing_time_seconds",
    documentation="Cache processing time in seconds",
    labelnames=["cache_type", "hit"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0),
)


@dataclass
class CacheMetric:
    tenant_id: str
    cache_type: str
    hit: bool
    processing_time_ms: int
    timestamp: float


class CacheMetricsTracker:
    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client
        self.metrics_key = "analytics:cache_metrics"

    async def record_hit(
        self, tenant_id: str, cache_type: str, processing_time_ms: int
    ) -> None:
        await self._record(tenant_id, cache_type, True, processing_time_ms)

    async def record_miss(
        self, tenant_id: str, cache_type: str, processing_time_ms: int
    ) -> None:
        await self._record(tenant_id, cache_type, False, processing_time_ms)

    async def _record(
        self, tenant_id: str, cache_type: str, hit: bool, processing_time_ms: int
    ) -> None:
        metric = CacheMetric(
            tenant_id=tenant_id,
            cache_type=cache_type,
            hit=hit,
            processing_time_ms=processing_time_ms,
            timestamp=time.time(),
        )

        _cache_processing_time.labels(
            cache_type=cache_type, hit=str(hit).lower()
        ).observe(processing_time_ms / 1000.0)
        if hit:
            _cache_hits_total.labels(cache_type=cache_type, tenant=tenant_id).inc()
        else:
            _cache_misses_total.labels(cache_type=cache_type, tenant=tenant_id).inc()

        try:
            await self.redis.lpush(
                self.metrics_key,
                json.dumps(
                    {
                        "tenant_id": metric.tenant_id,
                        "cache_type": metric.cache_type,
                        "hit": metric.hit,
                        "processing_time_ms": metric.processing_time_ms,
                        "timestamp": metric.timestamp,
                    }
                ),
            )
            await self.redis.ltrim(self.metrics_key, 0, 9999)
        except Exception:
            logger.exception("Failed to record cache metric")

    async def get_stats(self, tenant_id: str | None = None) -> dict[str, Any]:
        try:
            all_metrics = await self.redis.lrange(self.metrics_key, 0, -1)
        except Exception:
            return {
                "total": 0,
                "hit_rate": 0.0,
                "l1_hits": 0,
                "l2_hits": 0,
                "misses": 0,
            }

        total = 0
        hits = 0
        l1_hits = 0
        l2_hits = 0

        for item in all_metrics:
            try:
                metric = json.loads(item)
            except (json.JSONDecodeError, TypeError):
                continue

            if tenant_id and metric.get("tenant_id") != tenant_id:
                continue

            total += 1
            if metric.get("hit"):
                hits += 1
                if metric.get("cache_type") == "L1":
                    l1_hits += 1
                else:
                    l2_hits += 1

        return {
            "total": total,
            "hit_rate": round(hits / total, 4) if total > 0 else 0.0,
            "l1_hits": l1_hits,
            "l2_hits": l2_hits,
            "misses": total - hits,
        }
