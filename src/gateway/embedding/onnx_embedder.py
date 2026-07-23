from __future__ import annotations

import logging
from typing import Any

import numpy as np

from src.gateway.config import settings

logger = logging.getLogger(__name__)


class ONNXEmbedder:
    def __init__(self, model_path: str | None = None):
        self.model_path = model_path or settings.embedding_model_path
        self.session = None
        self.tokenizer = None
        self._loaded = False

    async def _load_model(self) -> None:
        if self._loaded:
            return
        try:
            import onnxruntime as ort
            from transformers import AutoTokenizer

            self.tokenizer = AutoTokenizer.from_pretrained(
                "sentence-transformers/all-MiniLM-L6-v2"
            )
            self.session = ort.InferenceSession(
                self.model_path,
                providers=["CPUExecutionProvider"],
            )
            self._loaded = True
            logger.info("ONNX model loaded successfully")
        except ImportError:
            logger.warning("onnxruntime not installed; using fallback embedding")
            self._loaded = False
        except Exception:
            logger.exception("Failed to load ONNX model")
            self._loaded = False

    async def embed(self, text: str) -> list[float]:
        await self._load_model()

        if not self._loaded:
            return self._fallback_embed(text)

        try:
            inputs = self.tokenizer(  # type: ignore[misc]
                text, padding=True, truncation=True, return_tensors="np", max_length=128
            )
            outputs = self.session.run(None, dict(inputs.items()))  # type: ignore[attr-defined]
            embedding = self._mean_pooling(outputs[0], inputs["attention_mask"])
            return embedding[0].tolist()
        except Exception:
            logger.exception("Embedding generation failed")
            return self._fallback_embed(text)

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        results = []
        for text in texts:
            embedding = await self.embed(text)
            results.append(embedding)
        return results

    def _mean_pooling(self, token_embeddings: Any, attention_mask: Any) -> Any:
        input_mask_expanded = np.expand_dims(attention_mask, axis=-1).astype(float)
        return np.sum(token_embeddings * input_mask_expanded, axis=1) / np.clip(
            np.sum(input_mask_expanded, axis=1), a_min=1e-9, a_max=None
        )

    def _fallback_embed(self, text: str) -> list[float]:
        import hashlib

        hash_bytes = hashlib.sha256(text.encode()).digest()
        seed = int.from_bytes(hash_bytes[:4], "big")
        rng = np.random.RandomState(seed)
        return rng.randn(settings.embedding_dimension).tolist()
