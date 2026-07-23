import pytest


class TestL1Cache:
    @pytest.mark.asyncio
    async def test_cache_set_and_get(self, tenant_id, sample_prompt, sample_response):
        from src.gateway.cache.l1_cache import L1Cache

        redis = await _fake_redis()
        cache = L1Cache(redis)

        result = await cache.get(tenant_id, sample_prompt)
        assert result is None

        await cache.set(tenant_id, sample_prompt, sample_response)

        result = await cache.get(tenant_id, sample_prompt)
        assert result is not None
        assert result["id"] == sample_response["id"]

    @pytest.mark.asyncio
    async def test_cache_miss(self, tenant_id, sample_prompt):
        from src.gateway.cache.l1_cache import L1Cache

        redis = await _fake_redis()
        cache = L1Cache(redis)

        result = await cache.get(tenant_id, sample_prompt)
        assert result is None

    @pytest.mark.asyncio
    async def test_cache_delete(self, tenant_id, sample_prompt, sample_response):
        from src.gateway.cache.l1_cache import L1Cache

        redis = await _fake_redis()
        cache = L1Cache(redis)

        await cache.set(tenant_id, sample_prompt, sample_response)
        await cache.delete(tenant_id, sample_prompt)

        result = await cache.get(tenant_id, sample_prompt)
        assert result is None


class TestCacheController:
    @pytest.mark.asyncio
    async def test_lookup_miss(self, tenant_id, sample_prompt):
        from src.gateway.cache.cache_controller import CacheController
        from src.gateway.cache.l1_cache import L1Cache
        from src.gateway.cache.l2_cache import L2Cache

        redis = await _fake_redis()
        l1 = L1Cache(redis)
        astra = _FakeAstraClient()
        embedder = _FakeEmbedder()
        l2 = L2Cache(astra, embedder)
        controller = CacheController(l1, l2)

        result = await controller.lookup(tenant_id, sample_prompt)
        assert result is None

    @pytest.mark.asyncio
    async def test_store_and_lookup_l1(self, tenant_id, sample_prompt, sample_response):
        from src.gateway.cache.cache_controller import CacheController
        from src.gateway.cache.l1_cache import L1Cache
        from src.gateway.cache.l2_cache import L2Cache

        redis = await _fake_redis()
        l1 = L1Cache(redis)
        astra = _FakeAstraClient()
        embedder = _FakeEmbedder()
        l2 = L2Cache(astra, embedder)
        controller = CacheController(l1, l2)

        await controller.store(tenant_id, sample_prompt, sample_response)

        result = await controller.lookup(tenant_id, sample_prompt)
        assert result is not None
        assert result["id"] == sample_response["id"]


class TestWeightedFairQueue:
    @pytest.mark.asyncio
    async def test_enqueue_dequeue(self, tenant_id):
        from src.gateway.wfq.wfq_scheduler import WeightedFairQueue

        redis = await _fake_redis()
        wfq = WeightedFairQueue(redis)

        job_id = await wfq.enqueue(tenant_id, {"task": "test"}, priority=10)
        assert job_id is not None

        length = await wfq.get_queue_length()
        assert length == 1

        job = await wfq.dequeue()
        assert job is not None
        assert job["tenant_id"] == tenant_id
        assert job["payload"]["task"] == "test"

    @pytest.mark.asyncio
    async def test_empty_queue(self):
        from src.gateway.wfq.wfq_scheduler import WeightedFairQueue

        redis = await _fake_redis()
        wfq = WeightedFairQueue(redis)

        job = await wfq.dequeue()
        assert job is None


class _FakeAstraClient:
    async def similarity_search(self, *args, **kwargs):
        return []

    async def upsert(self, *args, **kwargs):
        pass


class _FakeEmbedder:
    async def embed(self, text):
        import hashlib

        import numpy as np

        seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:4], "big")
        rng = np.random.RandomState(seed)
        return rng.randn(384).tolist()

    async def embed_batch(self, texts):
        return [await self.embed(t) for t in texts]


async def _fake_redis():
    from redis.asyncio import Redis

    client = Redis(decode_responses=True)
    try:
        await client.ping()
        return client
    except Exception:
        pytest.skip("Redis not available")
