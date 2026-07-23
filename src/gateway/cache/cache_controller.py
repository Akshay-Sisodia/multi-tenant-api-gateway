from __future__ import annotations

import hashlib
import logging
from typing import Any

from prometheus_client import Counter, Histogram

from src.gateway.cache.l1_cache import L1Cache
from src.gateway.cache.l2_cache import L2Cache
from src.gateway.otel.instrumentation import get_tracer

logger = logging.getLogger(__name__)

_cache_lookups = Counter(
    name="gateway_cache_lookups_total",
    documentation="Cache lookup results",
    labelnames=["result", "tenant"],
)

_cache_duration = Histogram(
    name="gateway_cache_lookup_duration_seconds",
    documentation="Cache lookup duration in seconds",
    labelnames=["layer"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0),
)


class CacheController:
    def __init__(self, l1_cache: L1Cache, l2_cache: L2Cache):
        self.l1 = l1_cache
        self.l2 = l2_cache

    async def lookup(self, tenant_id: str, prompt: str) -> dict[str, Any] | None:
        tracer = get_tracer("cache")
        with tracer.start_as_current_span("cache.lookup") as span:
            span.set_attribute("tenant_id", tenant_id)

            import time

            t0 = time.monotonic()
            result = await self.l1.get(tenant_id, prompt)
            _cache_duration.labels(layer="L1").observe(time.monotonic() - t0)
            if result:
                span.set_attribute("cache_hit", True)
                span.set_attribute("cache_layer", "L1")
                _cache_lookups.labels(result="hit_L1", tenant=tenant_id).inc()
                return result

            t0 = time.monotonic()
            result = await self.l2.search(tenant_id, prompt)
            _cache_duration.labels(layer="L2").observe(time.monotonic() - t0)
            if result:
                await self.l1.promote_from_l2(tenant_id, prompt, result)
                span.set_attribute("cache_hit", True)
                span.set_attribute("cache_layer", "L2")
                _cache_lookups.labels(result="hit_L2", tenant=tenant_id).inc()
                return result

            span.set_attribute("cache_hit", False)
            _cache_lookups.labels(result="miss", tenant=tenant_id).inc()
            return None

    async def store(
        self, tenant_id: str, prompt: str, response: dict[str, Any]
    ) -> None:
        tracer = get_tracer("cache")
        with tracer.start_as_current_span("cache.store") as span:
            span.set_attribute("tenant_id", tenant_id)
            prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()

            await self.l1.set(tenant_id, prompt, response)

            await self.l2.store(tenant_id, prompt, response, prompt_hash)
