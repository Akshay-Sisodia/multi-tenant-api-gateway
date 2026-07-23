from __future__ import annotations

import time

from prometheus_client import Counter, Gauge, Histogram
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from src.gateway.config import settings

PREFIX = settings.otel_metrics_prefix

http_requests_total = Counter(
    name=f"{PREFIX}_http_requests_total",
    documentation="Total HTTP requests",
    labelnames=["method", "path", "status"],
)

http_requests_in_flight = Gauge(
    name=f"{PREFIX}_http_requests_in_flight",
    documentation="Currently in-flight HTTP requests",
    labelnames=["method"],
)

http_request_duration_seconds = Histogram(
    name=f"{PREFIX}_http_request_duration_seconds",
    documentation="HTTP request duration in seconds",
    labelnames=["method", "path", "status"],
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
)


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        method = request.method
        path = request.url.path

        http_requests_in_flight.labels(method=method).inc()
        start = time.monotonic()

        try:
            response = await call_next(request)
        except Exception:
            status = 500
            http_requests_total.labels(method=method, path=path, status=status).inc()
            dur = max(time.monotonic() - start, 0)
            http_request_duration_seconds.labels(
                method=method, path=path, status=status
            ).observe(dur)
            raise
        else:
            status = response.status_code
            http_requests_total.labels(method=method, path=path, status=status).inc()
            dur = max(time.monotonic() - start, 0)
            http_request_duration_seconds.labels(
                method=method, path=path, status=status
            ).observe(dur)
        finally:
            http_requests_in_flight.labels(method=method).dec()

        return response
