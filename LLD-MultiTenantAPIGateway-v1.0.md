# Low-Level Design (LLD) - Multi-Tenant API Gateway
**Version:** 1.0 | **Date:** 2026-07-21 | **Status:** Approved

## 1. Core Interfaces

### 1.1 Rate Limiter Interface
```python
from typing import Dict, Any, Optional
from dataclasses import dataclass
import redis.asyncio as redis
import logging

logger = logging.getLogger(__name__)

@dataclass
class RateLimitResult:
    """Result from rate limit evaluation."""
    allowed: bool
    limit: int
    remaining: int
    reset_time: int

class TokenBucketLimiter:
    """Redis-backed token bucket rate limiter with Lua scripts."""
    
    def __init__(
        self,
        redis_client: redis.Redis,
        prefix: str = "rate_limit",
        global_limit: int = 1000000,
        tenant_limit: int = 100000,
        user_limit: int = 10000
    ):
        self.redis = redis_client
        self.prefix = prefix
        self.global_limit = global_limit
        self.tenant_limit = tenant_limit
        self.user_limit = user_limit
    
    async def check_rate_limit(
        self,
        tenant_id: str,
        user_id: str,
        limits: Optional[Dict[str, int]] = None
    ) -> RateLimitResult:
        """
        Atomic rate limit check using Lua script.
        
        Evaluates three token buckets atomically:
        1. Global gateway limit
        2. Per-tenant limit
        3. Per-user limit within that tenant
        
        Lua Script pseudocode:
            local global_key = "tokens:" .. KEYS[1]
            local tenant_key = "tokens:tenant:" .. KEYS[2]
            local user_key = "tokens:user:" .. KEYS[2] .. ":" .. KEYS[3]
            
            local global_ok = redis.call('DECR', global_key)
            local tenant_ok = redis.call('DECR', tenant_key)
            local user_ok = redis.call('DECR', user_key)
            
            if global_ok >= 0 and tenant_ok >= 0 and user_ok >= 0 then
                return {1, 0, ARGV[1], ARGV[2], ARGV[3]}
            else
                if global_ok < 0 then redis.call('INCR', global_key) end
                if tenant_ok < 0 then redis.call('INCR', tenant_key) end
                if user_ok < 0 then redis.call('INCR', user_key) end
                return {0, ARGV[1], ARGV[2], ARGV[3], 0}
            end
        """
        pass
    
    async def get_usage_stats(
        self,
        tenant_id: str,
        user_id: str
    ) -> Dict[str, int]:
        """Get current token usage statistics."""
        pass
```

### 1.2 Cache Controller Interface
```python
from typing import Optional, Any
import hashlib
import json

class CacheController:
    """Multi-layer semantic cache controller."""
    
    def __init__(
        self,
        redis_client: Any,
        astra_client: Any,
        embedder: Any,
        similarity_threshold: float = 0.95
    ):
        self.redis = redis_client
        self.astra = astra_client
        self.embedder = embedder
        self.threshold = similarity_threshold
    
    async def lookup(
        self,
        tenant_id: str,
        prompt: str
    ) -> Optional[Dict[str, Any]]:
        """
        Two-layer cache lookup.
        
        Layer 1: Exact match via Redis hash
        Layer 2: Semantic match via Astra DB vector search
        
        Args:
            tenant_id: Tenant namespace
            prompt: Input prompt to find cached response for
            
        Returns:
            Cached response or None if miss
        """
        # L1: Exact match
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
        cache_key = f"cache:{tenant_id}:{prompt_hash}"
        
        cached = await self.redis.get(cache_key)
        if cached:
            logger.info("L1 cache hit", extra={"tenant": tenant_id})
            return json.loads(cached)
        
        # L2: Semantic match
        embedding = await self.embedder.embed(prompt)
        results = await self.astra.similarity_search(
            embedding,
            filter={"tenant_id": tenant_id},
            threshold=self.threshold,
            limit=1
        )
        
        if results:
            logger.info("L2 cache hit", extra={"tenant": tenant_id})
            # Promote to L1
            await self.redis.setex(
                cache_key,
                86400,  # 24h TTL
                json.dumps(results[0])
            )
            return results[0]
        
        logger.info("Cache miss", extra={"tenant": tenant_id})
        return None
    
    async def store(
        self,
        tenant_id: str,
        prompt: str,
        response: Dict[str, Any]
    ) -> None:
        """
        Store response in both cache layers.
        
        L1: Redis hash (24h TTL)
        L2: Astra DB vector (persistent)
        """
        # L1 store
        prompt_hash = hashlib.sha256(prompt.encode()).hexdigest()
        cache_key = f"cache:{tenant_id}:{prompt_hash}"
        await self.redis.setex(cache_key, 86400, json.dumps(response))
        
        # L2 store (async, non-blocking)
        embedding = await self.embedder.embed(prompt)
        await self.astra.upsert(
            vector=embedding,
            metadata={
                "tenant_id": tenant_id,
                "prompt_hash": prompt_hash,
                "prompt": prompt,
                "response": response["content"],
                "created_at": time.time()
            }
        )
```

### 1.3 Weighted Fair Queue Interface
```python
from typing import Dict, Any
import uuid
import time

class WeightedFairQueue:
    """Redis ZSET-based weighted fair queue for background jobs."""
    
    def __init__(self, redis_client: Any):
        self.redis = redis_client
        self.queue_key = "bg_queue"
        self.job_data_prefix = "job_data:"
    
    async def enqueue(
        self,
        tenant_id: str,
        payload: Dict[str, Any],
        priority: int = 50
    ) -> str:
        """
        Enqueue a background job with priority.
        
        Args:
            tenant_id: Tenant identifier
            payload: Job payload
            priority: Priority (0-100, 0=highest)
            
        Returns:
            Job ID for tracking
        """
        job_id = str(uuid.uuid4())
        now = time.time()
        
        # Use inverted score for ZSET (lower = higher priority)
        score = priority * 1_000_000 + int(now * 1000)
        
        pipeline = self.redis.pipeline()
        pipeline.zadd(self.queue_key, {job_id: score})
        pipeline.hset(
            f"{self.job_data_prefix}{job_id}",
            mapping={
                "tenant_id": tenant_id,
                "payload": json.dumps(payload),
                "timestamp": now,
                "status": "queued"
            }
        )
        pipeline.expire(f"{self.job_data_prefix}{job_id}", 86400)
        await pipeline.execute()
        
        return job_id
    
    async def dequeue(self) -> Optional[Dict[str, Any]]:
        """Dequeue highest-priority job."""
        result = await self.redis.zpopmin(self.queue_key)
        if not result:
            return None
        
        job_id, score = result[0]
        job_data = await self.redis.hgetall(f"{self.job_data_prefix}{job_id}")
        
        if job_data:
            return {
                "job_id": job_id,
                "tenant_id": job_data[b"tenant_id"].decode(),
                "payload": json.loads(job_data[b"payload"]),
                "timestamp": float(job_data[b"timestamp"])
            }
        
        return None
    
    async def get_queue_length(self) -> int:
        """Get current queue size."""
        return await self.redis.zcard(self.queue_key)
```

## 2. Database Schema

### 2.1 PostgreSQL Configuration
```sql
-- Tenant configurations
CREATE TABLE tenants (
    id VARCHAR(255) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    tier VARCHAR(50) NOT NULL DEFAULT 'standard',
    llm_provider VARCHAR(100) NOT NULL DEFAULT 'openai',
    llm_model VARCHAR(100) NOT NULL DEFAULT 'gpt-4',
    max_requests_per_minute INTEGER NOT NULL DEFAULT 1000,
    max_tokens_per_minute BIGINT NOT NULL DEFAULT 100000,
    api_key VARCHAR(255),
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- Rate limit buckets (Redis - cached)
-- Not stored in PostgreSQL for performance
-- Schema: tokens:{type}:{tenant_id}:{user_id?}
```

### 2.2 Redis Data Structures
```redis
# Token buckets
tokens:global -> INTEGER          # Global rate limit
tokens:tenant:{tenant_id} -> INTEGER   # Per-tenant limit
tokens:user:{tenant_id}:{user_id} -> INTEGER  # Per-user limit

# Cache
cache:{tenant_id}:{prompt_hash} -> JSON  # L1 cache entry

# Queue
bg_queue -> ZSET                    # Weighted Fair Queue
job_data:{job_id} -> HASH           # Job data
```

### 2.3 Astra DB Collections
```yaml
# Vector collection for semantic cache
collection_name: "semantic_cache"
dimension: 1536  # OpenAI embedding dimension
metric: "cosine"
index_type: "hnsw"  # High-performance ANN index

# Metadata fields
tenant_id: string
prompt_hash: string
prompt: string
response: string
created_at: number
```

## 3. API Endpoints

### 3.1 Main Proxy Endpoint
```http
POST /v1/chat/completions
Content-Type: application/json
Authorization: Bearer <jwt_token>

{
  "model": "gpt-4",
  "messages": [
    {"role": "user", "content": "Hello"}
  ],
  "stream": true,
  "temperature": 0.7,
  "max_tokens": 1000
}
```

### 3.2 Rate Limit Headers
```http
HTTP/1.1 200 OK
X-RateLimit-Limit: 1000
X-RateLimit-Remaining: 987
X-RateLimit-Reset: 1626880000

HTTP/1.1 429 Too Many Requests
Retry-After: 30
X-RateLimit-Limit: 1000
X-RateLimit-Remaining: 0
```

## 4. Error Handling

### 4.1 Error Response Format
```json
{
  "error": {
    "code": "rate_limit_exceeded",
    "message": "Rate limit exceeded for tenant",
    "details": {
      "limit": 1000,
      "remaining": 0,
      "reset_time": 1626880000
    }
  }
}
```

### 4.2 Error Codes
| Code | HTTP Status | Description |
|------|-------------|-------------|
| invalid_jwt | 401 | Invalid or expired JWT |
| rate_limit_exceeded | 429 | Rate limit exceeded |
| cache_miss | 200 | No cache hit, proxying |
| upstream_error | 502 | Upstream provider error |
| timeout | 504 | Request timeout |

## 5. Performance Requirements

| Component | Target Latency (P95) |
|-----------|---------------------|
| JWT validation | < 5ms |
| Rate limit check | < 5ms |
| L1 cache lookup | < 5ms |
| L2 cache lookup | < 20ms |
| Embedding generation | < 10ms |
| Total proxy time | < 50ms |
