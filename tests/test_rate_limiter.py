import pytest


class TestTokenBucketLimiter:
    @pytest.mark.asyncio
    async def test_allow_request_when_tokens_available(self, tenant_id, user_id):
        from src.gateway.rate_limiter.token_bucket import TokenBucketLimiter

        redis = await _fake_redis()
        limiter = TokenBucketLimiter(
            redis, global_limit=10, tenant_limit=5, user_limit=3
        )

        result = await limiter.check_rate_limit(tenant_id, user_id)

        assert result.allowed is True
        assert result.remaining >= 0

    @pytest.mark.asyncio
    async def test_deny_when_no_tokens(self, tenant_id, user_id):
        from src.gateway.rate_limiter.token_bucket import TokenBucketLimiter

        redis = await _fake_redis()
        limiter = TokenBucketLimiter(
            redis, global_limit=0, tenant_limit=0, user_limit=0
        )

        result = await limiter.check_rate_limit(tenant_id, user_id)

        assert result.allowed is False
        assert result.remaining == 0

    @pytest.mark.asyncio
    async def test_get_usage_stats(self, tenant_id, user_id):
        from src.gateway.rate_limiter.token_bucket import TokenBucketLimiter

        redis = await _fake_redis()
        limiter = TokenBucketLimiter(
            redis, global_limit=100, tenant_limit=50, user_limit=10
        )
        await redis.set("tokens:global", 80)
        await redis.set(f"tokens:tenant:{tenant_id}", 40)
        await redis.set(f"tokens:user:{tenant_id}:{user_id}", 5)

        stats = await limiter.get_usage_stats(tenant_id, user_id)

        assert stats["global_remaining"] == 80
        assert stats["tenant_remaining"] == 40
        assert stats["user_remaining"] == 5

    @pytest.mark.asyncio
    async def test_rate_limit_result_dataclass(self):
        from src.gateway.rate_limiter.token_bucket import RateLimitResult

        result = RateLimitResult(allowed=True, limit=100, remaining=99, reset_time=1000)

        assert result.allowed is True
        assert result.limit == 100
        assert result.remaining == 99
        assert result.reset_time == 1000


async def _fake_redis():
    from redis.asyncio import Redis

    client = Redis(decode_responses=True)
    try:
        await client.ping()
        return client
    except Exception:
        pytest.skip("Redis not available")
