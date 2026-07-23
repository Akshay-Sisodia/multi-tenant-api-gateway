from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from typing import Any

import prometheus_client
import redis.asyncio as redis
from fastapi import Depends, FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse

from src.gateway.analytics.cache_metrics import CacheMetricsTracker
from src.gateway.auth.jwt_middleware import validate_token
from src.gateway.cache.cache_controller import CacheController
from src.gateway.cache.l1_cache import L1Cache
from src.gateway.cache.l2_cache import L2Cache
from src.gateway.config import settings
from src.gateway.embedding.onnx_embedder import ONNXEmbedder
from src.gateway.otel.instrumentation import (
    setup_opentelemetry,
    shutdown_opentelemetry,
)
from src.gateway.otel.logging_setup import setup_logging
from src.gateway.otel.metrics_middleware import MetricsMiddleware
from src.gateway.proxy.stream_handler import (
    proxy_non_streaming_response,
    proxy_streaming_response,
)
from src.gateway.proxy.upstream_client import UpstreamClient
from src.gateway.rate_limiter.token_bucket import TokenBucketLimiter

logger = logging.getLogger(__name__)

redis_client: redis.Redis | None = None
rate_limiter: TokenBucketLimiter | None = None
cache_controller: CacheController | None = None
upstream_client: UpstreamClient | None = None
embedder: ONNXEmbedder | None = None
metrics_tracker: CacheMetricsTracker | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global \
        redis_client, \
        rate_limiter, \
        cache_controller, \
        upstream_client, \
        embedder, \
        metrics_tracker

    setup_logging()

    redis_client = redis.from_url(
        settings.redis_url,
        max_connections=settings.redis_max_connections,
        decode_responses=True,
    )

    embedder = ONNXEmbedder()
    l1 = L1Cache(redis_client)
    astra_client = _get_astra_client()
    l2 = L2Cache(astra_client, embedder)
    cache_controller = CacheController(l1, l2)

    rate_limiter = TokenBucketLimiter(
        redis_client=redis_client,
        global_limit=settings.global_rate_limit,
        tenant_limit=settings.tenant_rate_limit,
        user_limit=settings.user_rate_limit,
    )

    upstream_client = UpstreamClient()
    metrics_tracker = CacheMetricsTracker(redis_client)

    logger.info("Gateway started", extra={"redis_url": settings.redis_url})
    yield

    if upstream_client:
        await upstream_client.close()
    if redis_client:
        await redis_client.close()

    shutdown_opentelemetry()


app = FastAPI(
    title="Multi-Tenant API Gateway",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if settings.otel_metrics_enabled:
    app.add_middleware(MetricsMiddleware)

setup_opentelemetry(app)


def _get_astra_client():
    if settings.astra_db_endpoint and settings.astra_db_token:
        try:
            from astrapy import DataAPIClient

            client = DataAPIClient(settings.astra_db_token)
            return client.get_database(settings.astra_db_endpoint)
        except ImportError:
            logger.warning("astrapy not installed; using stub Astra client")
            return _StubAstraClient()
        except Exception:
            logger.exception("Failed to create Astra client")
            return _StubAstraClient()
    logger.warning("Astra DB not configured; using stub client")
    return _StubAstraClient()


class _StubAstraClient:
    async def similarity_search(self, *_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    async def upsert(self, *_args: Any, **_kwargs: Any) -> None:
        pass


@app.get("/health")
async def health() -> dict[str, str | bool]:
    redis_ok = False
    try:
        if redis_client:
            await redis_client.ping()
            redis_ok = True
    except Exception:
        pass

    return {
        "status": "healthy" if redis_ok else "degraded",
        "redis": redis_ok,
        "version": "1.0.0",
    }


@app.get("/metrics")
async def metrics() -> Response:
    return Response(
        content=prometheus_client.generate_latest(),
        media_type=prometheus_client.CONTENT_TYPE_LATEST,
    )


@app.get("/v1/models")
async def list_models(_auth: dict[str, Any] = Depends(validate_token)):  # noqa: B008
    from src.gateway.proxy.upstream_client import PROVIDER_CONFIGS

    models = []
    for provider, config in PROVIDER_CONFIGS.items():
        for model in config["models"]:
            models.append(
                {
                    "id": model,
                    "provider": provider,
                    "object": "model",
                    "created": 0,
                    "owned_by": provider,
                }
            )
    return {"object": "list", "data": models}


@app.post("/v1/test/completions", response_model=None)
async def test_completion(
    request: Request,
    _auth: dict[str, Any] = Depends(validate_token),  # noqa: B008
) -> JSONResponse:
    body = await request.json()
    return JSONResponse(
        content={
            "id": "test-completion",
            "object": "chat.completion",
            "model": body.get("model", "test-model"),
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": "This is a mock response for load testing.",
                    },
                    "finish_reason": "stop",
                }
            ],
            "usage": {
                "prompt_tokens": 10,
                "completion_tokens": 8,
                "total_tokens": 18,
            },
        }
    )


@app.post("/v1/chat/completions", response_model=None)
async def proxy_completion(
    request: Request,
    auth: dict[str, Any] = Depends(validate_token),  # noqa: B008
) -> StreamingResponse | JSONResponse:
    tenant_id = auth["tenant_id"]
    user_id = auth["sub"]

    body = await request.json()
    stream = body.get("stream", True)

    assert rate_limiter is not None
    rate_result = await rate_limiter.check_rate_limit(tenant_id, user_id)
    if not rate_result.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "error": {
                    "code": "rate_limit_exceeded",
                    "message": "Rate limit exceeded",
                    "details": {
                        "limit": rate_result.limit,
                        "remaining": rate_result.remaining,
                        "reset_time": rate_result.reset_time,
                    },
                }
            },
            headers={
                "X-RateLimit-Limit": str(rate_result.limit),
                "X-RateLimit-Remaining": str(rate_result.remaining),
                "X-RateLimit-Reset": str(rate_result.reset_time),
                "Retry-After": "30",
            },
        )

    prompt = _extract_prompt(body)
    cache_start = time.time()

    assert cache_controller is not None
    cached_response = await cache_controller.lookup(tenant_id, prompt)
    cache_time = int((time.time() - cache_start) * 1000)

    if cached_response:
        assert metrics_tracker is not None
        await metrics_tracker.record_hit(
            tenant_id, "L1" if "prompt_hash" in cached_response else "L2", cache_time
        )
        return JSONResponse(content=cached_response)

    assert metrics_tracker is not None
    await metrics_tracker.record_miss(tenant_id, "L1", cache_time)

    provider = auth.get("provider", "openai")
    api_key = auth.get("api_key", "")

    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Upstream API key not configured for tenant",
        )

    try:
        if stream:
            return await proxy_streaming_response(
                upstream_client, provider, api_key, body
            )
        else:
            response = await proxy_non_streaming_response(
                upstream_client, provider, api_key, body
            )
            _trigger_background_cache(tenant_id, prompt, response)
            return JSONResponse(content=response)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Upstream provider error",
        ) from exc


def _extract_prompt(body: dict[str, Any]) -> str:
    messages = body.get("messages", [])
    return " ".join(m.get("content", "") for m in messages if m.get("content"))


def _trigger_background_cache(
    tenant_id: str, prompt: str, response: dict[str, Any]
) -> None:
    import asyncio

    async def _store() -> None:
        try:
            assert cache_controller is not None
            await cache_controller.store(tenant_id, prompt, response)
        except Exception:
            logger.exception("Background cache write failed")

    asyncio.ensure_future(_store())  # noqa: RUF006
