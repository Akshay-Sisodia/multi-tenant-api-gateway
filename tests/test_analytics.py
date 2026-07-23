import pytest


class TestCacheMetricsTracker:
    @pytest.mark.asyncio
    async def test_record_and_get_stats(self, tenant_id):
        from src.gateway.analytics.cache_metrics import CacheMetricsTracker

        redis = await _fake_redis()
        tracker = CacheMetricsTracker(redis)

        await tracker.record_hit(tenant_id, "L1", 5)
        await tracker.record_hit(tenant_id, "L2", 15)
        await tracker.record_miss(tenant_id, "L1", 3)

        stats = await tracker.get_stats()
        assert stats["total"] == 3
        assert stats["l1_hits"] == 1
        assert stats["l2_hits"] == 1
        assert stats["misses"] == 1
        assert stats["hit_rate"] > 0

    @pytest.mark.asyncio
    async def test_get_stats_filtered_by_tenant(self, tenant_id):
        from src.gateway.analytics.cache_metrics import CacheMetricsTracker

        redis = await _fake_redis()
        tracker = CacheMetricsTracker(redis)

        await tracker.record_hit(tenant_id, "L1", 5)
        await tracker.record_hit("other-tenant", "L2", 10)

        stats = await tracker.get_stats(tenant_id)
        assert stats["total"] == 1

        stats_all = await tracker.get_stats()
        assert stats_all["total"] == 2


async def _fake_redis():
    from redis.asyncio import Redis

    client = Redis(decode_responses=True)
    try:
        await client.ping()
        return client
    except Exception:
        pytest.skip("Redis not available")
