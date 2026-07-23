# PROJECT 2: MULTI-TENANT API GATEWAY & SEMANTIC CACHE
**PRD Document** | Version 1.0 | Date: 2026-07-21 | Status: Approved

## 1. EXECUTIVE SUMMARY

The Multi-Tenant API Gateway provides a reverse proxy architecture for enterprise clients to access upstream LLM providers with advanced rate limiting, semantic caching, and tenant isolation. Built on FastAPI with Redis and Astra DB, this system delivers ultra-low latency AI inference while preventing abuse and maximizing resource utilization.

**Business Value:**
- 3x performance improvement through intelligent caching
- Enterprise-grade rate limiting to prevent API abuse
- Semantic search capabilities for enhanced relevance
- Centralized management of multiple LLM providers
- Real-time analytics and monitoring

**Key Differentiators:**
- Multi-layer caching (exact match + semantic similarity)
- Lua-scripted atomic token bucket rate limiting
- Per-tenant and per-user consumption tracking
- Hybrid ONNX/Astra DB embedding strategy
- Automatic cache invalidation on upstream model updates

---

## 2. TECHNICAL ARCHITECTURE

### 2.1 High-Level Architecture
```
┌─────────────────────────────────────────────────────────────┐
│                    FASTAPI GATEWAY                           │
│ ┌──────────────┐ ┌──────────────┐ ┌──────────────────────┐ │
│ │   JWT Auth   │ │ Rate Limiting│ │    Cache Lookup      │ │
│ │  Middleware  │ │ Traffic Ctrl │ │   (Redis + Astra)     │ │
│ └──────────────┘ └──────────────┘ └──────────────────────┘ │
│                       │                                      │
│                       ▼                                      │
│ ┌───────────────────────────────────────────────────────┐ │
│ │                 REQUEST FLOW                           │ │
│ │                                                      │ │
│ │ 1. Validate JWT → Extract tenant/user                 │ │
│ │ 2. Check rate limits (global + per-tenant + per-user) │ │
│ │ 3. Check exact cache match (Redis hash)               │ │
│ │ 4. If miss, check semantic cache (Astra DB ANN)      │ │
│ │ 5. Route to upstream LLM (streamed response)          │ │
│ │ 6. Trigger async cache write                         │ │
│ └───────────────────────────────────────────────────────┘ │
│                             │                              │
│                             ▼                              │
│ ┌───────────────────────────────────────────────────────┐ │
│ │                RESPONSE FLOW                            │ │
│ │                                                      │ │
│ │ 1. Stream LLM response directly to client            │ │
│ │ 2. Trigger background cache write in Astra DB        │ │
│ │ 3. Update Redis L1 cache asynchronously               │ │
│ └───────────────────────────────────────────────────────┘ │
```

### 2.2 Core Components

#### 2.2.1 FastAPI Gateway
- **Main Endpoint:** `POST /v1/chat/completions`
- **Protocol:** OpenAI-compatible API format
- **Authentication:** JWT Bearer tokens with tenant/user extraction
- **Streaming:** Server-Sent Events for real-time response streaming
- **Middleware:** CORS, rate limiting, request/response logging

#### 2.2.2 Traffic Controller
- **Rate Limiting:** Lua scripts in Redis for atomic operations
- **Token Buckets:** Three-tiered (global, tenant, user)
- **Queue Management:** WFQ (Weighted Fair Queue) for background jobs
- **HTTP 429:** Immediate rejection for rate violations
- **Batch Processing:** ZSET queue for non-time-sensitive requests

#### 2.2.3 Cache Controller
- **L1 Cache:** Redis hash table (exact matches)
- **L2 Cache:** Astra DB vector search (semantic similarity)
- **Embedding:** Local ONNX model for prompt encoding
- **Matching:** Cosine similarity > 0.95 for cache hits
- **Invalidation:** Automatic updates on LLM model changes

#### 2.2.4 Integration Layer
- **Upstream Providers:** OpenAI, Anthropic, Google (configurable)
- **Load Balancing:** Weighted round-robin per provider
- **Fallback:** Automatic provider switching on failures
- **Monitoring:** Real-time provider health checks

### 2.3 Data Models

```sql
-- tenant configurations
CREATE TABLE tenants (
    id VARCHAR(255) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    tier VARCHAR(50) NOT NULL,
    llm_provider VARCHAR(100) NOT NULL,
    llm_model VARCHAR(100) NOT NULL,
    max_requests_per_minute INTEGER NOT NULL,
    max_tokens_per_minute BIGINT NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);

-- user rate limits
CREATE TABLE user_rate_limits (
    tenant_id VARCHAR(255) NOT NULL,
    user_id VARCHAR(255) NOT NULL,
    requests_used INTEGER DEFAULT 0,
    tokens_used BIGINT DEFAULT 0,
    reset_time TIMESTAMP WITH TIME ZONE NOT NULL,
    PRIMARY KEY (tenant_id, user_id)
);

-- cache hits/misses
CREATE TABLE cache_analytics (
    id BIGSERIAL PRIMARY KEY,
    tenant_id VARCHAR(255) NOT NULL,
    cache_type VARCHAR(10) NOT NULL,  -- 'L1' or 'L2'
    hit BOOLEAN NOT NULL,
    request_time TIMESTAMP WITH TIME ZONE DEFAULT NOW(),
    processing_time_ms INTEGER NOT NULL
);

-- provider metrics
CREATE TABLE provider_metrics (
    id BIGSERIAL PRIMARY KEY,
    provider VARCHAR(100) NOT NULL,
    model VARCHAR(100) NOT NULL,
    success_rate FLOAT NOT NULL,
    avg_latency_ms FLOAT NOT NULL,
    request_count INTEGER NOT NULL,
    error_count INTEGER NOT NULL,
    recorded_at TIMESTAMP WITH TIME ZONE DEFAULT NOW()
);
```

---

## 3. INTERFACE SPECIFICATIONS

### 3.1 Rate Limiting Interface
```python
async def evaluate_rate_limit(
    tenant_id: str, 
    user_id: str, 
    tier_limits: Dict[str, int], 
    redis_client: Any
) -> bool:
    """
    Atomic rate limit evaluation using Redis Lua scripts.
    
    Token Bucket System:
    - Global bucket: Shared across all tenants
    - Tenant bucket: Per-tenant consumption
    - User bucket: Per-user consumption within tenant
    
    Lua Script (pseudocode):
    local global_key = "tokens:global"
    local tenant_key = "tokens:tenant_" .. tenant_id
    local user_key = "tokens:user_" .. tenant_id .. "_" .. user_id
    
    local global_ok = redis.call('DECR', global_key)
    local tenant_ok = redis.call('DECR', tenant_key)
    local user_ok = redis.call('DECR', user_key)
    
    if global_ok >= 0 and tenant_ok >= 0 and user_ok >= 0 then
        return 1
    else
        redis.call('INCR', global_key)  -- restore if increment not possible
        redis.call('INCR', tenant_key)
        redis.call('INCR', user_key)
        return 0
    end
    
    Args:
        tenant_id: Tenant identifier
        user_id: User identifier  
        tier_limits: Rate limits from tenant configuration
        redis_client: Redis connection
        
    Returns:
        True if request allowed, False if rate limited
    """
    pass
```

### 3.2 Semantic Cache Interface
```python
async def check_semantic_cache(
    tenant_id: str, 
    prompt: str, 
    embedding_model: Any, 
    vector_db: Any
) -> Optional[str]:
    """
    Multi-layer semantic cache lookup.
    
    Phase 1: L1 Exact Match (Redis)
    1. Generate hash of prompt: SHA256(prompt)
    2. Check Redis hash: redis.hash_get("prompt_hashes", prompt_hash)
    3. If hit, return cached response and metrics
    
    Phase 2: L2 Semantic Match (Astra DB)
    1. Generate embedding: embedding_model.encode(prompt)
    2. Perform ANN search in Astra DB
    3. filter: {"tenant_id": tenant_id}
    4. limit: 5 results, threshold: 0.95 similarity
    5. If match found, return cached response
    
    Phase 3: Cache Miss
    Return None (proceed to upstream provider)
    
    Args:
        tenant_id: Tenant identifier
        prompt: User prompt text
        embedding_model: Local ONNX model instance
        vector_db: Astra DB client connection
        
    Returns:
        Cached response text if hit, None otherwise
    """
    pass
```

### 3.3 Background Queue Interface
```python
async def queue_background_request(
    tenant_id: str, 
    payload: Dict[str, Any], 
    priority: int, 
    redis_client: Any
) -> str:
    """
    Add non-time-sensitive request to background queue.
    
    WFQ Implementation:
    - Priority queue using Redis ZSET with priority as score
    - Thread-safe ZADD/ZPOPMIN operations
    - Job tracking with unique job_id
    - Automatic cleanup of processed jobs
    
    Redis Command:
    redis.zadd("bg_queue", priority, job_id)
    redis.hset("job_data:" .. job_id, mapping=payload)
    
    Args:
        tenant_id: Tenant identifier
        payload: Request body and metadata
        priority: 1-100 (1=highest priority)
        redis_client: Redis connection
        
    Returns:
        Unique job_id for client polling
    """
    pass
```

### 3.4 Main Gateway Interface
```python
@app.post("/v1/chat/completions")
async def proxy_completion(
    request: Request, 
    body: dict
) -> StreamingResponse:
    """
    Complete request processing pipeline for LLM completions.
    
    Processing Steps:
    
    1. Extract JWT Authentication
    - Parse Authorization header
    - Validate JWT signature
    - Extract tenant_id and user_id
    - Validate tenant status and permissions
    
    2. Rate Limit Validation
    - Fetch tenant configuration
    - Check global, tenant, and user buckets
    - Return HTTP 429 if any bucket empty
    - Execute Lua script atomically
    
    3. Cache Lookup
    - L1: Check Redis hash for exact match
    - L2: Perform semantic search in Astra DB
    - Return cached response if similarity > 0.95
    - Track cache hit/miss metrics
    
    4. Upstream Routing
    - Select LLM provider based on tenant config
    - Stream response via HTTP client
    - Update request metrics
    
    5. Background Cache Write
    - Trigger async Astra DB insertion
    - Update Redis L1 cache in background
    - Track embedding generation metrics
    
    Args:
        request: FastAPI Request object
        body: Parsed request body
        
    Returns:
        StreamingResponse with LLM output
        
    Raises:
        HTTPException: 401 for auth failures
        HTTPException: 429 for rate limits
        HTTPException: 502 for upstream errors
    """
    pass
```

---

## 4. IMPLEMENTATION REQUIREMENTS

### 4.1 Functional Requirements
1. **Rate Limiting**
   - Global API limits (1M requests/minute)
   - Per-tenant limits configurable (100K-1M/min)
   - Per-user limits within tenant (10K/min)
   - Token-based billing integration

2. **Caching**
   - Exact match cache with 24h TTL
   - Semantic similarity with 0.95 threshold
   - Automatic cache warming from frequently used prompts
   - Cache invalidation on model updates

3. **Multi-Tenant Features**
   - Tenant isolation for all data
   - Role-based access control
   - Custom provider configurations
   - Usage analytics per tenant/user

### 4.2 Non-Functional Requirements
1. **Performance**
   - Request processing latency < 50ms (95th percentile)
   - Cache hit rate > 80%
   - Throughput > 10,000 requests/minute

2. **Reliability**
   - 99.99% uptime SLA
   - Automatic failover between providers
   - Circuit breaker patterns
   - Comprehensive logging and monitoring

3. **Scalability**
   - Horizontal scaling with load balancer
   - Redis cluster configuration
   - Astra DB read replicas
   - Auto-scaling based on metrics

### 4.3 Integration Requirements
1. **External Services**
   - OpenAI API v1
   - Anthropic API v2
   - Google AI Platform
   - Stripe billing (optional)

2. **Database Schema**
   - PostgreSQL for configuration
   - Redis for caching
   - Astra DB for vector storage

### 4.4 Security Requirements
1. **Authentication**
   - JWT with RS256 signature
   - Token refresh mechanisms
   - Audit logging for all access

2. **Authorization**
   - RBAC with tenant-scoped permissions
   - API key management
   - CORS configuration

---

## 5. DEVELOPER DELIVERABLES

### 5.1 Stream 1: Traffic Control (Systems/Redis Engineer)
**Deliverables:**
1. **Lua Scripts Implementation**
   - Global token bucket script
   - Tenant token bucket script
   - User token bucket script
   - Batch request queue manager

2. **Redis Infrastructure**
   - Redis cluster configuration
   - Lua script deployment pipeline
   - Metrics collection for rate limiting

3. **WFQ Algorithm**
   - Redis ZSET-based weighted fair queue
   - Priority calculation engine
   - Job tracking and cleanup

### 5.2 Stream 2: Caching Layer (AI/Data Engineer)
**Deliverables:**
1. **Embedding Service**
   - ONNX model integration
   - Batch embedding generation
   - Embedding cache warm-up

2. **Semantic Cache**
   - Astra DB collection configuration
   - ANN search optimization
   - Similarity threshold tuning

3. **Cache Analytics**
   - Hit/miss tracking
   - Performance monitoring
   - Cache effectiveness metrics

### 5.3 Stream 3: Gateway Proxy (API/Platform Engineer)
**Deliverables:**
1. **FastAPI Implementation**
   - Complete OpenAI-compatible API
   - JWT authentication middleware
   - Streaming response handlers
   - OpenTelemetry integration

2. **Load Balancing**
   - Provider health monitoring
   - Automatic failover
   - Request routing logic

3. **End-to-End Testing**
   - Cache penetration tests
   - Rate limiting validation
   - Load testing scripts

---

## 6. TESTING & VALIDATION

### 6.1 Unit Tests
- Lua script execution verification
- Redis atomic operations
- Embedding generation validation
- JWT token parsing

### 6.2 Integration Tests
- Full request lifecycle simulation
- Cache hit/miss scenarios
- Rate limit boundary testing
- Tenant isolation validation

### 6.3 Performance Tests
- Cache efficiency measurements
- Rate limiting overhead
- Scaling behavior under load
- Memory utilization patterns

### 6.4 Security Tests
- JWT token manipulation attempts
- Rate limit bypass scenarios
- Cache injection attacks
- SQL injection prevention

---

## 7. DEPLOYMENT & OPERATIONS

### 7.1 Infrastructure Requirements
```yaml
docker-compose:
  version: '3.8'
  services:
    api-gateway:
      build: ./gateway
      ports:
        - "8000:8000"
      environment:
        - REDIS_URL=redis://redis:6379
        - ASTRA_DB_ENDPOINT=${ASTRA_DB_ENDPOINT}
        - ASTRA_DB_TOKEN=${ASTRA_DB_TOKEN}
      depends_on:
        - redis
        - astra-db
        
    redis:
      image: redis:7-alpine
      command: redis-server --appendonly yes
      volumes:
        - redis_data:/data
      ports:
        - "6379:6379"
        
    astra-db:
      image: aviatorinteractive/astra-db:latest
      environment:
        - ASTRA_DB_ID=${ASTRA_DB_ID}
        - ASTRA_DB_TOKEN=${ASTRA_DB_TOKEN}
      volumes:
        - astra_data:/data
      ports:
        - "9042:9042"
```

### 7.2 Monitoring & Observability
- **Metrics:** Request latency, cache hit rate, error rates
- **Logging:** Structured JSON with correlation IDs
- **Alerting:** Rate limit exhaustion, cache cold, provider failures
- **Dashboard:** Real-time API gateway status

### 7.3 Scaling Strategy
- Horizontal pod autoscaling
- Redis cluster mode
- Astra DB auto-scaling
- CDN integration for static assets

---

## 8. RISK ASSESSMENT

| Risk | Probability | Impact | Mitigation |
|------|-------------|--------|------------|
| Redis failure | Medium | High | Redis Sentinel, backup redis |
| Cache poisoning | Low | High | Request validation, MAC authentication |
| Provider downtime | Medium | Medium | Multi-provider configuration |
| Rate limit miscalculation | Low | Medium | Regular audit of token bucket logic |

---

## 9. SUCCESS CRITERIA

1. **Functional:**
   - 99.99% uptime with automatic failover
   - Cache hit rate > 80% within 30 days
   - All rate limits accurately enforced

2. **Performance:**
   - 95th percentile latency < 50ms
   - Throughput > 10,000 req/min
   - Cache hit time < 5ms

3. **Operational:**
   - Zero-downtime deployments
   - Complete audit trail
   - Automated scaling
