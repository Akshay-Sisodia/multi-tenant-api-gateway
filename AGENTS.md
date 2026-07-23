# Development Guide (AGENTS.md) - Multi-Tenant API Gateway
**Version:** 1.0 | **Date:** 2026-07-21 | **Status:** Approved

## Project Overview
Enterprise-grade reverse proxy for LLM providers with advanced rate limiting, semantic caching, and tenant isolation. Handles **500K concurrent requests** with <50ms latency.

---

## 👨‍💻 Developer Stream 1: Traffic Control

**Primary Areas:**
- `src/gateway/rate_limiter/` - Lua scripts + Redis token buckets
- `src/gateway/wfq/` - Weighted Fair Queue scheduler
- `src/gateway/envoy/` - Envoy filter chain configuration

**Key Implementation Files:**
- `src/gateway/rate_limiter/lua_scripts/global_bucket.lua`
- `src/gateway/rate_limiter/lua_scripts/tenant_bucket.lua`
- `src/gateway/rate_limiter/lua_scripts/user_bucket.lua`
- `src/gateway/wfq/wfq_scheduler.py`
- `src/gateway/envoy/envoy.yaml`

**Team Requirements:**
- **Required Skills:** Redis, Lua, Token bucket algorithms, Envoy configuration
- **Performance Targets:** < 5ms rate limit check, Atomic operations at 500K req/s
- **Meeting Cadence:** Daily standups, Technical reviews Wednesday

**Implementation Standards:**
```python
# Atomic rate limiting with Lua
EVAL "
local global_key = 'tokens:global'
local tenant_key = 'tokens:tenant_' .. KEYS[1]
local user_key = 'tokens:user_' .. KEYS[1] .. '_' .. KEYS[2]

local global_ok = redis.call('DECR', global_key)
local tenant_ok = redis.call('DECR', tenant_key)
local user_ok = redis.call('DECR', user_key)

if global_ok >= 0 and tenant_ok >= 0 and user_ok >= 0 then
    return 1
else
    -- Restore tokens if any bucket is empty
    if global_ok < 0 then redis.call('INCR', global_key) end
    if tenant_ok < 0 then redis.call('INCR', tenant_key) end
    if user_ok < 0 then redis.call('INCR', user_key) end
    return 0
end
" 2 tenant_id user_id global_limit tenant_limit user_limit
```

---

## 👨‍💻 Developer Stream 2: Caching Layer

**Primary Areas:**
- `src/gateway/cache/` - L1 (Redis) and L2 (Astra DB) cache
- `src/gateway/embedding/` - ONNX model embedding generation
- `src/gateway/analytics/` - Cache hit/miss tracking

**Key Implementation Files:**
- `src/gateway/cache/l1_cache.py` - Redis exact match cache
- `src/gateway/cache/l2_cache.py` - Astra DB semantic cache
- `src/gateway/embedding/onnx_embedder.py` - Local embedding model
- `src/gateway/analytics/cache_metrics.py` - Performance tracking

**Team Requirements:**
- **Required Skills:** ONNX, Astra DB, Redis, Vector search algorithms
- **Performance Targets:** < 10ms L1/L2 cache lookup, > 80% cache hit rate
- **Meeting Cadence:** Daily standups, Weekly demos

**Implementation Standards:**
```python
# Two-layer cache lookup
class CacheController:
    """Multi-layer semantic cache with automatic population."""
    
    async def lookup(self, tenant_id: str, prompt: str) -> Optional[dict]:
        # L1: Exact match via Redis hash
        cache_key = self._hash_prompt(prompt, tenant_id)
        cached = await self.redis.get(cache_key)
        if cached:
            return json.loads(cached)
        
        # L2: Semantic match via Astra DB
        embedding = await self.embedder.embed(prompt)
        matches = await self.astra.similarity_search(
            embedding,
            filter={"tenant_id": tenant_id},
            threshold=0.95,
            limit=1
        )
        if matches:
            return matches[0]
        
        return None  # Cache miss - proceed to upstream
```

---

## 👨‍💻 Developer Stream 3: Gateway Proxy

**Primary Areas:**
- `src/gateway/api/` - FastAPI endpoints
- `src/gateway/auth/` - JWT validation and middleware
- `src/gateway/proxy/` - Upstream routing and streaming
- `src/gateway/otel/` - OpenTelemetry instrumentation

**Key Implementation Files:**
- `src/gateway/api/main.py` - FastAPI application
- `src/gateway/auth/jwt_middleware.py` - JWT validation
- `src/gateway/proxy/upstream_client.py` - LLM provider client
- `src/gateway/proxy/stream_handler.py` - SSE streaming

**Team Requirements:**
- **Required Skills:** FastAPI, JWT/OAuth2, Streaming, OpenTelemetry
- **Performance Targets:** < 50ms API latency, 10K+ req/min per node
- **Meeting Cadence:** Daily standups, Sprint reviews

**Implementation Standards:**
```python
# Main proxy endpoint
@app.post("/v1/chat/completions")
async def proxy_completion(
    request: Request,
    body: Dict[str, Any],
    auth: Dict[str, Any] = Depends(validate_token)
) -> StreamingResponse:
    """
    Handle completion request with full pipeline.
    
    Pipeline:
    1. Extract JWT -> tenant_id, user_id
    2. Check rate limits (global + tenant + user)
    3. Check L1 cache (Redis hash)
    4. Check L2 cache (Astra DB semantic)
    5. Route to upstream (streamed response)
    6. Trigger background cache write
    """
    tenant_id = auth["tenant_id"]
    user_id = auth["sub"]
    
    # Rate limit check
    allowed = await rate_limiter.check(tenant_id, user_id)
    if not allowed:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
    
    # Cache check
    cached = await cache_controller.lookup(tenant_id, body["prompt"])
    if cached:
        return StreamingResponse(cached["response"])
    
    # Upstream routing
    provider = get_optimal_provider(tenant_id)
    response = await proxy_to_upstream(body, provider)
    
    # Background cache write
    background_tasks.add_task(
        cache_controller.store,
        tenant_id,
        body["prompt"],
        response
    )
    
    return StreamingResponse(response)
```

---

## 📋 PR Process

### Pull Request Template
```markdown
## Summary
[Brief description]

## Technical Details
- **Component Changed**: [traffic-control/cache/proxy]
- **Performance Impact**: [latency/throughput]
- **Security Impact**: [auth/cache/rate-limit]

## Testing
- **Unit Tests**: [paths, coverage]
- **Load Tests**: [req/s, p95 latency]
- **Integration Tests**: [scenarios]
```

### Naming Conventions
```
Files: rate_limiter.py, cache_controller.py
Classes: class TokenBucketLimiter, class CacheController
Functions: async def check_rate_limit(), async def lookup_cache()
Constants: RATE_LIMIT_WINDOW_SECONDS = 60
```

### Code Quality Gates
- **Coverage:** > 90% unit tests
- **Performance:** < 50ms P95 latency under load
- **Security:** No critical vulnerabilities (bandit)
- **Linting:** black, isort, flake8, mypy pass

---

## 🚀 Project Roadmap

### Phase 1 (Weeks 1-3): Foundation
- [ ] FastAPI gateway skeleton with Envoy
- [ ] Basic Redis cache setup
- [ ] JWT authentication middleware
- [ ] Unit test framework

### Phase 2 (Weeks 4-6): Rate Limiting & Caching
- [ ] Lua script token buckets (global/tenant/user)
- [ ] Redis L1 cache implementation
- [ ] Astra DB L2 semantic cache
- [ ] Integration tests

### Phase 3 (Weeks 7-9): Production Ready
- [ ] Weighted Fair Queue scheduler
- [ ] Upstream provider integration
- [ ] OpenTelemetry monitoring
- [ ] Load testing and optimization

### Phase 4 (Weeks 10-12): Scale & Optimize
- [ ] Multi-region deployment
- [ ] Auto-scaling setup
- [ ] Cost optimization
- [ ] Chaos testing

---

## 📊 Success Criteria

| Metric | Target |
|--------|--------|
| API Latency (P95) | < 50ms |
| Throughput | 10K req/min per node |
| Cache Hit Rate | > 80% |
| Rate Limit Accuracy | 100% |
| Availability | 99.99% |
| Cost per Request | < $0.003 |
