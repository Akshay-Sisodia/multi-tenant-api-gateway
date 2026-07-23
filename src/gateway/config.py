from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379")
    redis_max_connections: int = 50

    astra_db_endpoint: str = os.getenv("ASTRA_DB_ENDPOINT", "")
    astra_db_token: str = os.getenv("ASTRA_DB_TOKEN", "")
    astra_db_keyspace: str = os.getenv("ASTRA_DB_KEYSPACE", "gateway")
    astra_db_collection: str = "semantic_cache"

    jwt_secret: str = os.getenv("JWT_SECRET", "dev-secret-change-in-prod")
    jwt_algorithm: str = "HS256"
    jwt_token_expiry_minutes: int = 60

    embedding_model_path: str = os.getenv(
        "EMBEDDING_MODEL_PATH", "models/all-MiniLM-L6-v2.onnx"
    )
    embedding_dimension: int = 384
    similarity_threshold: float = 0.95

    global_rate_limit: int = 1000000
    tenant_rate_limit: int = 100000
    user_rate_limit: int = 10000

    rate_limit_prefix: str = "rate_limit"
    cache_prefix: str = "cache"
    cache_ttl_seconds: int = 86400
    queue_prefix: str = "bg_queue"
    job_data_prefix: str = "job_data:"

    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    log_format: str = os.getenv("LOG_FORMAT", "json")
    otel_enabled: bool = True
    otel_endpoint: str = os.getenv("OTEL_ENDPOINT", "http://localhost:4317")
    otel_metrics_enabled: bool = True
    otel_metrics_prefix: str = "gateway"
    otel_service_name: str = os.getenv("OTEL_SERVICE_NAME", "multi-tenant-api-gateway")

    max_retries: int = 3
    request_timeout_seconds: int = 60

    cors_origins: list[str] = field(
        default_factory=lambda: os.getenv("CORS_ORIGINS", "*").split(",")
    )


settings = Settings()
