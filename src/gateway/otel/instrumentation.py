from __future__ import annotations

import logging
from typing import Any

from src.gateway.config import settings

logger = logging.getLogger(__name__)

_tracer_provider: Any = None
_meter_provider: Any = None


def setup_opentelemetry(app):
    global _tracer_provider, _meter_provider

    if not settings.otel_enabled:
        logger.info("OpenTelemetry disabled")
        return

    try:
        from opentelemetry import trace
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        from opentelemetry.instrumentation.httpx import HttpxInstrumentor
        from opentelemetry.instrumentation.redis import RedisInstrumentor
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create(
            {
                "service.name": settings.otel_service_name,
                "service.version": "1.0.0",
                "deployment.environment": "production",
            }
        )

        _tracer_provider = TracerProvider(resource=resource)
        span_processor = BatchSpanProcessor(
            OTLPSpanExporter(endpoint=settings.otel_endpoint, insecure=True)
        )
        _tracer_provider.add_span_processor(span_processor)
        trace.set_tracer_provider(_tracer_provider)

        FastAPIInstrumentor.instrument_app(app)
        HttpxInstrumentor().instrument()
        RedisInstrumentor().instrument()

        logger.info("OpenTelemetry instrumentation configured")
    except ImportError:
        logger.warning(  # noqa: RUF100
            "OpenTelemetry packages not installed; skipping instrumentation"
        )
    except Exception:
        logger.exception("Failed to configure OpenTelemetry")


def shutdown_opentelemetry() -> None:
    if _tracer_provider is not None:
        try:
            _tracer_provider.shutdown()
            logger.debug("Tracer provider shut down")
        except Exception:
            logger.exception("Error shutting down tracer provider")


def get_tracer(name: str = "gateway") -> Any:
    try:
        from opentelemetry import trace  # type: ignore[attr-defined]

        return trace.get_tracer(name)
    except ImportError:
        return _NullTracer()


class _NullTracer:
    def start_span(self, *_args: Any, **_kwargs: Any) -> Any:
        return self

    def start_as_current_span(self, *_args: Any, **_kwargs: Any) -> Any:
        return self

    def __enter__(self) -> Any:
        return self

    def __exit__(self, *args: Any) -> None:
        pass

    def set_attribute(self, *args: Any, **kwargs: Any) -> None:
        pass

    def add_event(self, *args: Any, **kwargs: Any) -> None:
        pass

    def end(self) -> None:
        pass
