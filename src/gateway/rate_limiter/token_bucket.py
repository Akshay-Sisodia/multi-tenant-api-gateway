from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass

import redis.asyncio as redis
from prometheus_client import Counter

from src.gateway.otel.instrumentation import get_tracer

_rate_limit_decisions = Counter(
    name="gateway_rate_limit_decisions_total",
    documentation="Rate limit check decisions",
    labelnames=["allowed", "tenant"],
)

logger = logging.getLogger(__name__)

LUA_DIR = os.path.join(os.path.dirname(__file__), "lua_scripts")


def _load_lua(name: str) -> str:
    path = os.path.join(LUA_DIR, name)
    with open(path) as f:
        return f.read()


GLOBAL_BUCKET_SCRIPT = _load_lua("global_bucket.lua")
TENANT_BUCKET_SCRIPT = _load_lua("tenant_bucket.lua")
USER_BUCKET_SCRIPT = _load_lua("user_bucket.lua")
CHECK_ALL_SCRIPT = _load_lua("check_all_buckets.lua")


@dataclass
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_time: int


class TokenBucketLimiter:
    def __init__(
        self,
        redis_client: redis.Redis,
        prefix: str = "rate_limit",
        global_limit: int = 1000000,
        tenant_limit: int = 100000,
        user_limit: int = 10000,
        window_seconds: int = 60,
    ):
        self.redis = redis_client
        self.prefix = prefix
        self.global_limit = global_limit
        self.tenant_limit = tenant_limit
        self.user_limit = user_limit
        self.window_seconds = window_seconds

    async def check_rate_limit(
        self,
        tenant_id: str,
        user_id: str,
        limits: dict[str, int] | None = None,
    ) -> RateLimitResult:
        tracer = get_tracer("rate_limiter")
        with tracer.start_as_current_span("check_rate_limit") as span:
            span.set_attribute("tenant_id", tenant_id)
            span.set_attribute("user_id", user_id)

            g_limit = (
                limits.get("global", self.global_limit)
                if limits
                else self.global_limit
            )
            t_limit = (
                limits.get("tenant", self.tenant_limit)
                if limits
                else self.tenant_limit
            )
            u_limit = (
                limits.get("user", self.user_limit) if limits else self.user_limit
            )

            span.set_attribute("global_limit", g_limit)
            span.set_attribute("tenant_limit", t_limit)
            span.set_attribute("user_limit", u_limit)

            try:
                result = await self.redis.eval(
                    CHECK_ALL_SCRIPT,
                    2,
                    tenant_id,
                    user_id,
                    g_limit,
                    t_limit,
                    u_limit,
                    self.window_seconds,
                )
            except Exception:
                logger.exception("Rate limit check failed")
                span.set_attribute("error", True)
                span.set_attribute("allowed", True)
                return RateLimitResult(
                    allowed=True,
                    limit=999999,
                    remaining=999999,
                    reset_time=int(time.time()),
                )

            allowed = bool(result[0])
            reset_time = int(time.time()) + self.window_seconds

            span.set_attribute("allowed", allowed)
            span.set_attribute("remaining", result[3] if allowed else 0)

            _rate_limit_decisions.labels(
                allowed=str(allowed).lower(), tenant=tenant_id
            ).inc()

            return RateLimitResult(
                allowed=allowed,
                limit=result[1] if allowed else result[2],
                remaining=result[3] if allowed else 0,
                reset_time=reset_time,
            )

    async def get_usage_stats(self, tenant_id: str, user_id: str) -> dict[str, int]:
        pipe = self.redis.pipeline()
        pipe.get("tokens:global")
        pipe.get(f"tokens:tenant:{tenant_id}")
        pipe.get(f"tokens:user:{tenant_id}:{user_id}")
        results = await pipe.execute()

        return {
            "global_remaining": int(results[0]) if results[0] else self.global_limit,
            "tenant_remaining": int(results[1]) if results[1] else self.tenant_limit,
            "user_remaining": int(results[2]) if results[2] else self.user_limit,
        }
