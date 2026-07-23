# Observability & Instrumentation Guide
## Multi-Tenant API Gateway
**Version:** 1.0 | **Date:** 2026-07-21

## Overview
This document defines the observability strategy for the Multi-Tenant API Gateway. The gateway is the single entry point for all LLM traffic — observability here is critical for understanding usage patterns, detecting abuse, and measuring cache effectiveness.

Designed to work with OpenTelemetry natively, with adapters for Datadog, New Relic, Grafana Cloud, and ELK.

---

## 1. Metrics

### 1.1 Gateway Metrics (USE Framework)

```python
# src/gateway/observability/metrics.py
from opentelemetry import metrics

meter = metrics.get_meter("multi-tenant-gateway", "1.0.0")

# --- Utilization ---

requests_total: Counter = meter.create_counter(
    name="gateway.requests.total",
    description="Total requests received",
    unit="1",
)

active_connections: UpDownCounter = meter.create_up_down_counter(
    name="gateway.connections.active",
    description="Active concurrent connections",
    unit="1",
)

bandwidth_bytes: Counter = meter.create_counter(
    name="gateway.bandwidth.bytes",
    description="Total bandwidth in/out",
    unit="bytes",
)

# --- Saturation ---

rate_limit_exhausted: Counter = meter.create_counter(
    name="gateway.rate_limit.exhausted",
    description="Requests rejected due to rate limiting",
    unit="1",
)

queue_depth: UpDownCounter = meter.create_up_down_counter(
    name="gateway.queue.depth",
    description="Background queue depth",
    unit="1",
)

connection_pool_usage: UpDownCounter = meter.create_up_down_counter(
    name="gateway.connection_pool.usage",
    description="Connection pool utilization",
    unit="1",
)

# --- Errors ---

upstream_errors: Counter = meter.create_counter(
    name="gateway.upstream.errors",
    description="Upstream LLM provider errors",
    unit="1",
)

cache_errors: Counter = meter.create_counter(
    name="gateway.cache.errors",
    description="Cache operation failures",
    unit="1",
)

auth_errors: Counter = meter.create_counter(
    name="gateway.auth.errors",
    description="Authentication failures",
    unit="1",
)

# --- Cache Performance ---

cache_hits: Counter = meter.create_counter(
    name="gateway.cache.hits",
    description="Cache hit count",
    unit="1",
)

cache_misses: Counter = meter.create_counter(
    name="gateway.cache.misses",
    description="Cache miss count",
    unit="1",
)

cache_latency: Histogram = meter.create_histogram(
    name="gateway.cache.latency",
    description="Cache lookup duration",
    unit="ms",
)

# --- Provider Performance ---

upstream_latency: Histogram = meter.create_histogram(
    name="gateway.upstream.latency",
    description="Upstream LLM provider latency",
    unit="ms",
    boundaries=[50, 100, 200, 500, 1000, 2000, 5000],
)

upstream_tokens: Histogram = meter.create_histogram(
    name="gateway.upstream.tokens",
    description="Tokens consumed per request",
    unit="1",
)

# --- Tenant Metrics ---

tenant_requests: Counter = meter.create_counter(
    name="gateway.tenant.requests",
    description="Requests per tenant",
    unit="1",
)

tenant_tokens: Counter = meter.create_counter(
    name="gateway.tenant.tokens",
    description="Tokens consumed per tenant",
    unit="1",
)
```

### 1.2 Usage in Middleware

```python
# src/gateway/middleware/metrics_middleware.py
from opentelemetry import metrics
import time

class MetricsMiddleware:
    """FastAPI middleware for per-request instrumentation."""

    async def __call__(self, request: Request, call_next):
        start = time.time()
        tenant_id = request.state.tenant_id or "unknown"
        
        # Track active connections
        active_connections.add(1, {"tenant": tenant_id})
        requests_total.add(1, {
            "tenant": tenant_id,
            "method": request.method,
            "path": request.url.path
        })
        
        try:
            response = await call_next(request)
            
            # Record latency
            duration_ms = (time.time() - start) * 1000
            request.add_metric("latency_ms", duration_ms)
            
            # Track upstream latency if proxied
            if hasattr(request.state, "upstream_latency"):
                upstream_latency.record(
                    request.state.upstream_latency,
                    {"provider": request.state.provider}
                )
            
            return response
            
        except HTTPException as e:
            if e.status_code == 429:
                rate_limit_exhausted.add(1, {"tenant": tenant_id})
            raise
        finally:
            active_connections.add(-1, {"tenant": tenant_id})
```

### 1.3 Key Alert Rules

```yaml
# infra/monitoring/alerts.yml
groups:
  - name: api-gateway
    rules:
      # High rate limiting
      - alert: RateLimitBurst
        expr: rate(gateway_rate_limit_exhausted_total[5m]) > 100
        for: 1m
        labels: { severity: warning }
        annotations:
          summary: ">100 req/s being rate-limited"

      # Upstream degradation
      - alert: UpstreamLatencyHigh
        expr: histogram_quantile(0.95, rate(gateway_upstream_latency_ms_bucket[5m])) > 2000
        for: 2m
        labels: { severity: critical }
        annotations:
          summary: "P95 upstream latency > 2s"

      # Cache efficiency drop
      - alert: CacheHitRateLow
        expr: rate(gateway_cache_hits_total[5m]) / (rate(gateway_cache_hits_total[5m]) + rate(gateway_cache_misses_total[5m])) < 0.5
        for: 5m
        labels: { severity: warning }
        annotations:
          summary: "Cache hit rate below 50%"

      # Auth errors spike
      - alert: AuthErrorsSpike
        expr: rate(gateway_auth_errors_total[5m]) > 50
        for: 2m
        labels: { severity: warning }
        annotations:
          summary: "Auth errors > 50/5min — possible token issue"
```

---

## 2. Distributed Tracing

### 2.1 Trace Hierarchy

```
[Client] ──▶ [Envoy] ──▶ [FastAPI Gateway] ──▶ [Cache Check] ──▶ [Upstream LLM]
                │                │                     │                 │
              trace             span                 span              span
              ├──── rate_limit_check ────┤
              ├──── cache_lookup ────────┤
              ├──── provider_route ──────┤
              └──── streaming_response ──┘
```

### 2.2 Critical Trace Attributes

```python
async def proxy_completion(request: Request, body: dict):
    with tracer.start_as_current_span("proxy.chat_completion") as span:
        # Tenant context
        span.set_attribute("tenant.id", request.state.tenant_id)
        span.set_attribute("user.id", request.state.user_id)
        
        # Rate limiting
        with tracer.start_as_current_span("rate_limit.check") as rate_span:
            result = await evaluate_rate_limit(...)
            rate_span.set_attribute("rate_limit.allowed", result.allowed)
            rate_span.set_attribute("rate_limit.remaining", result.remaining)
        
        # Cache lookup
        with tracer.start_as_current_span("cache.lookup") as cache_span:
            cached = await check_semantic_cache(...)
            cache_span.set_attribute("cache.hit", cached is not None)
            cache_span.set_attribute("cache.layer", "l1" if cached else "l2")
        
        # Upstream call
        with tracer.start_as_current_span("upstream.call") as upstream_span:
            upstream_span.set_attribute("provider", selected_provider)
            upstream_span.set_attribute("model", body.get("model"))
            upstream_span.set_attribute("tokens.input", body.get("max_tokens", 0))
            
            response = await call_upstream(body)
            
            upstream_span.set_attribute("tokens.output", response.usage.total_tokens)
            upstream_span.set_attribute("http.status_code", response.status_code)
        
        span.set_attribute("cache.hit", cached is not None)
        span.set_attribute("total_latency_ms", duration_ms)
```

---

## 3. Structured Logging

### 3.1 Log Format

```json
{
  "timestamp": "2026-07-21T12:00:00.000Z",
  "level": "INFO",
  "logger": "gateway.proxy",
  "message": "Request completed",
  "trace_id": "abc123def456",
  "span_id": "span001",
  "tenant_id": "tenant-42",
  "user_id": "user-99",
  "method": "POST",
  "path": "/v1/chat/completions",
  "status_code": 200,
  "duration_ms": 345,
  "cache_hit": true,
  "cache_layer": "L1",
  "provider": "openai",
  "model": "gpt-4",
  "input_tokens": 150,
  "output_tokens": 200,
  "rate_limit_remaining": 987
}
```

### 3.2 Sensitive Data Redaction

```python
# src/gateway/middleware/logging_middleware.py
import re

SENSITIVE_FIELDS = {"api_key", "authorization", "secret", "token", "password"}

def sanitize_request_body(body: dict) -> dict:
    """Redact sensitive fields from logs."""
    sanitized = {}
    for key, value in body.items():
        if key.lower() in SENSITIVE_FIELDS:
            sanitized[key] = "***REDACTED***"
        elif isinstance(value, dict):
            sanitized[key] = sanitize_request_body(value)
        else:
            sanitized[key] = value
    return sanitized

# Log sanitized body only
logger.info("Request received", extra={"extra_fields": {
    "body": sanitize_request_body(body),
    "headers": {k: v for k, v in headers.items() if k.lower() not in SENSITIVE_FIELDS}
}})
```

---

## 4. Dashboards

### 4.1 Operational Dashboard (SRE)

| Panel | Metric | Query |
|-------|--------|-------|
| Request Rate | RPS | `sum(rate(gateway_requests_total[5m]))` |
| Error Rate | % Errors | `sum(rate(gateway_upstream_errors_total[5m])) / sum(rate(gateway_requests_total[5m]))` |
| Latency (P50/P95/P99) | ms | `histogram_quantile(0.99, rate(gateway_upstream_latency_ms_bucket[5m]))` |
| Rate Limit Exhaustion | req/s | `rate(gateway_rate_limit_exhausted_total[5m])` |
| Cache Hit Rate | % | `rate(gateway_cache_hits_total[5m]) / (rate(...hits...) + rate(...misses...))` |

### 4.2 Business Dashboard (Product)

| Panel | Metric | Query |
|-------|--------|-------|
| Active Tenants | count | `count by (tenant) (gateway_tenant_requests_total)` |
| Top Tenants by Usage | tokens | `topk(10, sum by (tenant) (rate(gateway_tenant_tokens_total[24h])))` |
| Provider Spend | $ | `sum(gateway_upstream_tokens_sum) * cost_per_token` |
| Cache Savings | $ | `(sum(gateway_cache_hits_total) * avg_cost_per_request) / 1000` |

---

## 5. Platform Integration

### 5.1 OpenTelemetry Collector Config

```yaml
# otel-collector-config.yml
receivers:
  otlp:
    protocols:
      grpc:
        endpoint: 0.0.0.0:4317
      http:
        endpoint: 0.0.0.0:4318

processors:
  batch:
    timeout: 1s
    send_batch_size: 1024
  attributes:
    actions:
      - key: deployment.environment
        value: production
        action: upsert

exporters:
  # Datadog
  datadog:
    api:
      key: ${DD_API_KEY}
      site: datadoghq.com
    
  # New Relic
  newrelic:
    apikey: ${NEW_RELIC_API_KEY}
    
  # Prometheus (for Grafana)
  prometheus:
    endpoint: 0.0.0.0:8889
    namespace: gateway
    
  # Loki (for logging)
  loki:
    endpoint: http://loki:3100/loki/api/v1/push

service:
  pipelines:
    traces:
      receivers: [otlp]
      processors: [batch, attributes]
      exporters: [datadog, newrelic]
    metrics:
      receivers: [otlp]
      processors: [batch]
      exporters: [prometheus]
    logs:
      receivers: [otlp]
      processors: [batch]
      exporters: [loki]
```

### 5.2 Cost Attribution

```python
# Per-tenant cost tracking
async def record_usage(tenant_id: str, tokens: int, provider: str):
    """Record usage for billing and cost analysis."""
    tenant_tokens.add(tokens, {
        "tenant": tenant_id,
        "provider": provider
    })
    
    # Emit to cost analytics system (Stripe, Chargebee, etc.)
    await cost_analytics.record_usage(
        tenant_id=tenant_id,
        metric="llm_tokens",
        value=tokens,
        provider=provider,
        timestamp=time.time()
    )
```

---

## 6. Health Endpoints

```python
@router.get("/health")
async def health():
    return {"status": "ok"}

@router.get("/health/ready")
async def readiness():
    checks = {
        "redis": await ping_redis(),
        "astra_db": await ping_astra(),
        "upstream_providers": await check_providers(),
        "envoy": await check_envoy_admin(),
    }
    healthy = all(checks.values())
    return JSONResponse(
        {"status": "ok" if healthy else "degraded", "checks": checks},
        status_code=200 if healthy else 503
    )

@router.get("/health/tenants/{tenant_id}")
async def tenant_health(tenant_id: str):
    """Per-tenant health: rate limit status, quota remaining."""
    remaining, limit = await get_tenant_quota(tenant_id)
    return {
        "tenant_id": tenant_id,
        "rate_limit_remaining": remaining,
        "rate_limit_total": limit,
        "quota_usage_pct": round((limit - remaining) / limit * 100, 1),
        "cache_hit_rate": await get_tenant_cache_hit_rate(tenant_id)
    }
```

---

## 7. Environment Variable Reference

```bash
# OpenTelemetry
OTEL_SERVICE_NAME=multi-tenant-gateway
OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4318
OTEL_TRACES_SAMPLER=parentbased_traceidratio
OTEL_TRACES_SAMPLER_ARG=0.1

# Datadog (alternative to OTLP)
DD_SERVICE=multi-tenant-gateway
DD_ENV=production
DD_APM_ENABLED=true

# New Relic (alternative to OTLP)  
NEW_RELIC_APP_NAME=multi-tenant-gateway
NEW_RELIC_LICENSE_KEY=${NEW_RELIC_LICENSE_KEY}

# Logging
LOG_LEVEL=INFO
LOG_FORMAT=json
LOG_OUTPUT=stdout
```

---

## 8. Sampling Strategy

| Request Type | Trace Sampling Rate | Rationale |
|-------------|-------------------|-----------|
| Cache hits | 0.1% | Cheap, well-understood path |
| Cache misses | 10% | Interesting performance variability |
| Errors / 4xx/5xx | 100% | Always capture failures |
| Slow requests (>2s) | 100% | Always capture outliers |
| Rate-limited | 1% | Enough to detect patterns |

```python
def dynamic_sampling_decision(request, duration_ms: float, status_code: int):
    if status_code >= 400:
        return True
    if duration_ms > 2000:
        return True
    if request.state.cache_hit is False:
        return random.random() < 0.1
    return random.random() < 0.001
```
