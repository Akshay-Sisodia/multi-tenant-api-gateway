from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator
from typing import Any

from fastapi.responses import StreamingResponse

from src.gateway.proxy.upstream_client import UpstreamClient

logger = logging.getLogger(__name__)


def build_openai_chunk(
    content: str, model: str, finish_reason: str | None = None
) -> str:
    chunk = {
        "id": "chatcmpl-" + str(hash(content))[:12],
        "object": "chat.completion.chunk",
        "created": 0,
        "model": model,
        "choices": [
            {
                "index": 0,
                "delta": {"content": content},
                "finish_reason": finish_reason,
            }
        ],
    }
    return f"data: {json.dumps(chunk)}\n\n"


async def proxy_streaming_response(
    upstream: UpstreamClient,
    provider: str,
    api_key: str,
    body: dict[str, Any],
) -> StreamingResponse:
    body["stream"] = True

    async def event_generator() -> AsyncGenerator[str, None]:
        full_content = ""
        try:
            async for chunk in upstream.proxy_stream(provider, api_key, body):
                decoded = chunk.decode("utf-8", errors="replace")
                for line in decoded.split("\n"):
                    line = line.strip()
                    if line.startswith("data: "):
                        yield line + "\n\n"
                        try:
                            data = json.loads(line[6:])
                            delta = data.get("choices", [{}])[0].get("delta", {})
                            content = delta.get("content", "")
                            full_content += content
                        except (json.JSONDecodeError, IndexError, KeyError):
                            pass
                    elif line:
                        yield line + "\n\n"

            yield "data: [DONE]\n\n"
        except Exception:
            logger.exception("Stream error")
            yield build_openai_chunk("", "unknown", "error")
            yield "data: [DONE]\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


async def proxy_non_streaming_response(
    upstream: UpstreamClient,
    provider: str,
    api_key: str,
    body: dict[str, Any],
) -> dict[str, Any]:
    body["stream"] = False
    return await upstream.proxy_non_stream(provider, api_key, body)
