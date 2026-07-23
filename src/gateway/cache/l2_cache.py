from __future__ import annotations

import logging
import time
from typing import Any

from src.gateway.config import settings

logger = logging.getLogger(__name__)


class L2Cache:
    def __init__(self, astra_client: Any, embedder: Any):
        self.astra = astra_client
        self.embedder = embedder
        self.collection = settings.astra_db_collection
        self.threshold = settings.similarity_threshold
        self.dimension = settings.embedding_dimension

    async def search(self, tenant_id: str, prompt: str) -> dict[str, Any] | None:
        try:
            embedding = await self.embedder.embed(prompt)
            results = await self.astra.similarity_search(
                self.collection,
                embedding,
                filter={"tenant_id": tenant_id},
                threshold=self.threshold,
                limit=1,
            )

            if results:
                logger.info(
                    "L2 cache hit",
                    extra={
                        "tenant": tenant_id,
                        "similarity": results[0].get("score", 0),
                    },
                )
                return {
                    "content": results[0]["response"],
                    "prompt_hash": results[0].get("prompt_hash"),
                }

            logger.info("L2 cache miss", extra={"tenant": tenant_id})
            return None
        except Exception:
            logger.exception("L2 cache search failed")
            return None

    async def store(
        self,
        tenant_id: str,
        prompt: str,
        response: dict[str, Any],
        prompt_hash: str,
    ) -> None:
        try:
            embedding = await self.embedder.embed(prompt)
            await self.astra.upsert(
                self.collection,
                vector=embedding,
                metadata={
                    "tenant_id": tenant_id,
                    "prompt_hash": prompt_hash,
                    "prompt": prompt,
                    "response": response.get("content", ""),
                    "created_at": time.time(),
                },
            )
        except Exception:
            logger.exception("L2 cache store failed")

    async def batch_search(
        self, tenant_id: str, prompts: list[str]
    ) -> list[dict[str, Any] | None]:
        embeddings = await self.embedder.embed_batch(prompts)
        results = []
        for _i, embedding in enumerate(embeddings):
            try:
                matches = await self.astra.similarity_search(
                    self.collection,
                    embedding,
                    filter={"tenant_id": tenant_id},
                    threshold=self.threshold,
                    limit=1,
                )
                results.append(
                    {
                        "content": matches[0]["response"],
                        "prompt_hash": matches[0].get("prompt_hash"),
                    }
                    if matches
                    else None
                )
            except Exception:
                results.append(None)
        return results
